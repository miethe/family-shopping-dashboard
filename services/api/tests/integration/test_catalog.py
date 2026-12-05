"""Catalog migration, picker routes, and recipient-safe recents."""

import shutil
import sys
from io import BytesIO
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.config import Config
from PIL import Image

from alembic import command
from app import import_mark
from app.core.config import settings
from app.models.person import Person
from app.models.person_binding import PersonBinding
from app.models.store import Store
from app.models.user import User

API = "/api/v1"


@pytest.mark.asyncio
async def test_catalog_search_pagination_and_dedupe(client, async_session, auth_headers):
    for kind in ("stores", "brands"):
        path = f"{API}/{kind}"
        for name in ("Zebra", "alpha", "Alpha Plus"):
            response = await client.post(path, headers=auth_headers, json={"name": name})
            assert response.status_code == 201, response.text
        first = (await client.get(path, headers=auth_headers, params={"limit": 1})).json()
        assert [row["name"] for row in first["items"]] == ["alpha"]
        second = (
            await client.get(
                path,
                headers=auth_headers,
                params={
                    "cursor": first["next_cursor"],
                    "limit": 2,
                },
            )
        ).json()
        assert [row["name"] for row in second["items"]] == ["Alpha Plus", "Zebra"]
        assert not second["has_more"]
        duplicate = (await client.post(path, headers=auth_headers, json={"name": " ALPHA "})).json()
        assert duplicate["id"] == first["items"][0]["id"]
        matched = (await client.get(path, headers=auth_headers, params={"q": "LPH"})).json()
        assert [row["name"] for row in matched["items"]] == ["alpha", "Alpha Plus"]
        literal = (await client.get(path, headers=auth_headers, params={"q": "%"})).json()
        assert literal["items"] == []
    legacy = Store(name="Étoile")
    async_session.add(legacy)
    await async_session.commit()
    result = await client.post(f"{API}/stores", headers=auth_headers, json={"name": "étoile"})
    assert result.json()["id"] == legacy.id

    guess = await client.get(
        f"{API}/brands/guess", headers=auth_headers, params={"gift_name": "ALPHA PLUS scarf"}
    )
    assert [row["name"] for row in guess.json()] == ["Alpha Plus", "alpha"]


@pytest.mark.asyncio
async def test_hidden_gift_never_contributes_to_recipient_recents(
    client,
    async_session,
    test_user,
    test_person,
    auth_service,
    auth_headers,
):
    async_session.add(PersonBinding(user_id=test_user.id, person_id=test_person.id, verified=True))
    buyer = User(email="synthetic-buyer@example.test", password_hash="unused")
    buyer_person = Person(display_name="Synthetic buyer")
    async_session.add_all([buyer, buyer_person])
    await async_session.flush()
    async_session.add(PersonBinding(user_id=buyer.id, person_id=buyer_person.id, verified=True))
    await async_session.commit()
    buyer_token = auth_service.create_access_token(user_id=buyer.id)
    buyer_headers = {"Authorization": f"Bearer {buyer_token}"}

    async def add(kind, name):
        response = await client.post(f"{API}/{kind}", headers=buyer_headers, json={"name": name})
        assert response.status_code == 201, response.text
        return response.json()["id"]

    visible = {
        "stores": await add("stores", "Visible shop"),
        "brands": await add("brands", "Visible brand"),
    }
    hidden = {
        "stores": await add("stores", "Surprise shop"),
        "brands": await add("brands", "Surprise brand"),
    }
    for name, ids, people in (
        ("Open idea", visible, []),
        ("Surprise idea", hidden, [test_person.id]),
    ):
        response = await client.post(
            f"{API}/gifts",
            headers=buyer_headers,
            json={
                "name": name,
                "person_ids": people,
                "brand_id": ids["brands"],
                "store_ids": [ids["stores"]],
            },
        )
        assert response.status_code == 201, response.text
        gift_id = response.json()["id"]
    assert (await client.get(f"{API}/gifts/{gift_id}", headers=auth_headers)).status_code == 404

    for kind in ("stores", "brands"):
        path = f"{API}/{kind}/recents"
        recipient_result = await client.get(path, headers=auth_headers)
        assert recipient_result.status_code == 200, recipient_result.text
        assert recipient_result.headers["cache-control"] == "private, no-store"
        assert [row["id"] for row in recipient_result.json()] == [visible[kind]]
        buyer_result = await client.get(path, headers=buyer_headers)
        assert {row["id"] for row in buyer_result.json()} == {visible[kind], hidden[kind]}


@pytest.mark.asyncio
async def test_capture_and_patch_gift_catalog_choices(client, auth_headers):
    async def create(path, data):
        response = await client.post(f"{API}/{path}", headers=auth_headers, json=data)
        assert response.status_code == 201, response.text
        return response.json()

    brand = await create("brands", {"name": "Test brand"})
    store = await create("stores", {"name": "Test shop"})
    gift = await create(
        "gifting/ideas",
        {
            "name": "Catalog idea",
            "brand_id": brand["id"],
            "store_ids": [store["id"], store["id"]],
        },
    )
    path = f"{API}/gifts/{gift['id']}"
    data = (await client.get(path, headers=auth_headers)).json()
    assert data["brand"]["id"] == brand["id"]
    assert [row["id"] for row in data["stores"]] == [store["id"]]
    invalid = await client.patch(
        path, headers=auth_headers, json={"brand_id": None, "store_ids": [999]}
    )
    assert invalid.status_code == 400
    unchanged = (await client.get(path, headers=auth_headers)).json()
    assert unchanged["brand_id"] == brand["id"]
    assert [row["id"] for row in unchanged["stores"]] == [store["id"]]
    cleared = await client.patch(
        path, headers=auth_headers, json={"brand_id": None, "store_ids": []}
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["brand"] is None
    assert cleared.json()["stores"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "suffix",
    [
        pytest.param(
            "svg",
            marks=pytest.mark.skipif(
                shutil.which("magick") is None and shutil.which("convert") is None,
                reason="SVG import requires ImageMagick (magick or convert on PATH)",
            ),
        ),
        "png",
    ],
)
async def test_imported_mark_is_square_and_flag_gated(
    suffix, client, async_engine, auth_headers, tmp_path, monkeypatch
):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    monkeypatch.setattr(
        import_mark, "async_session_maker", async_sessionmaker(async_engine, expire_on_commit=False)
    )
    monkeypatch.setattr(settings, "CATALOG_MARKS_DIR", str(tmp_path / "instance"))
    source = tmp_path / f"square.{suffix}"
    if suffix == "svg":
        source.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8">'
            '<rect width="8" height="8" fill="#eab123"/></svg>'
        )
    else:
        Image.new("RGB", (8, 4), "#eab123").save(source)
    response = await client.post(
        f"{API}/stores", headers=auth_headers, json={"name": "Sample shop"}
    )
    store_path = f"{API}/stores/{response.json()['id']}"
    ref = await import_mark.import_mark("store", "sample shop", source)
    mark_path = f"{API}/catalog-marks/{ref}"
    assert (await client.get(store_path, headers=auth_headers)).json()["mark_url"] is None
    assert (await client.get(mark_path)).status_code == 404
    monkeypatch.setattr(settings, "CATALOG_MARKS_ENABLED", True)
    mark = await client.get(mark_path)
    assert mark.status_code == 200, mark.text
    assert mark.headers["content-type"] == "image/png"
    assert mark.headers["cache-control"] == "public, no-cache"
    with Image.open(BytesIO(mark.content)) as image:
        assert image.size == (256, 256)
        if suffix == "png":
            assert image.getpixel((128, 63)) == (0, 0, 0, 0)
            assert image.getpixel((128, 64)) == (234, 177, 35, 255)
            assert image.getpixel((128, 191)) == (234, 177, 35, 255)
            assert image.getpixel((128, 192)) == (0, 0, 0, 0)
    assert (
        await client.get(mark_path, headers={"If-None-Match": mark.headers["etag"]})
    ).status_code == 304
    selected = (await client.get(store_path, headers=auth_headers)).json()
    assert selected["mark_url"] == f"/catalog-marks/{ref}"
    monkeypatch.setattr(settings, "CATALOG_MARKS_ENABLED", False)
    assert (
        await client.get(mark_path, headers={"If-None-Match": mark.headers["etag"]})
    ).status_code == 404


def test_import_mark_cli_refuses_svg_without_imagemagick(tmp_path, monkeypatch, capsys):
    source = tmp_path / "mark.svg"
    source.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"/>')
    monkeypatch.setattr(shutil, "which", lambda name: None)
    argv = ["import-mark", "--kind", "store", "--name", "Sample shop", "--file", str(source)]
    monkeypatch.setattr(sys, "argv", argv)

    with pytest.raises(SystemExit) as exit_info:
        import_mark.main()

    assert exit_info.value.code == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == (
        "import-mark: SVG import requires ImageMagick (magick or convert on PATH)\n"
    )


def test_migration_preserves_gifts_and_does_not_duplicate_starters(tmp_path, monkeypatch):
    path = tmp_path / "catalog.db"
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{path}")
    api_dir = Path(__file__).parents[2]
    config = Config(str(api_dir / "alembic.ini"))
    config.set_main_option("script_location", str(api_dir / "alembic"))
    engine = sa.create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE gifts (id INTEGER PRIMARY KEY, name TEXT)")
            connection.exec_driver_sql(
                "CREATE TABLE stores (id INTEGER PRIMARY KEY, name TEXT, url TEXT)"
            )
            connection.exec_driver_sql("INSERT INTO gifts VALUES (1, 'Original idea')")
            connection.exec_driver_sql(
                "INSERT INTO stores VALUES (1, 'target', 'https://example.test')"
            )
        command.stamp(config, "cf05_apple_linking")
        for _ in range(2):
            command.upgrade(config, "cf06_catalog_marks")
            with engine.begin() as connection:
                assert connection.exec_driver_sql("SELECT * FROM gifts").one() == (
                    1,
                    "Original idea",
                    None,
                )
                assert connection.exec_driver_sql("SELECT count(*) FROM stores").scalar_one() == 24
                assert connection.exec_driver_sql("SELECT count(*) FROM brands").scalar_one() == 8
                assert connection.exec_driver_sql(
                    "SELECT url, domain FROM stores WHERE id = 1"
                ).one() == ("https://example.test", "target.com")
                assert (
                    sa.inspect(connection).get_foreign_keys("gifts")[0]["referred_table"]
                    == "brands"
                )
            command.downgrade(config, "cf05_apple_linking")
            with engine.begin() as connection:
                assert connection.exec_driver_sql("SELECT * FROM gifts").one() == (
                    1,
                    "Original idea",
                )
                assert "brands" not in sa.inspect(connection).get_table_names()
    finally:
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("directory", ["brands", "stores"])
async def test_entering_same_name_does_not_disclose_hidden_catalog_entry(
    client, auth_headers, async_session, auth_service, directory
):
    from app.models.user import User

    peer = User(email="catalog-peer@example.test", password_hash="unused")
    async_session.add(peer)
    await async_session.commit()
    peer_headers = {"Authorization": f"Bearer {auth_service.create_access_token(peer.id)}"}
    path = f"{API}/{directory}"
    data = {"name": "Private draft catalog entry"}
    first = await client.post(path, headers=auth_headers, json=data)
    assert first.status_code == 201, first.text
    assert (await client.get(path, headers=peer_headers)).json()["items"] == []
    if directory == "stores":
        first_path = f"{path}/{first.json()['id']}"
        assert (await client.get(first_path, headers=peer_headers)).status_code == 404

    second = await client.post(path, headers=peer_headers, json=data)
    assert second.status_code == 201, second.text
    assert second.json()["id"] != first.json()["id"]
    assert (await client.get(path, headers=peer_headers)).json()["items"][0]["id"] == second.json()["id"]
    assert (await client.post(path, headers=peer_headers, json=data)).json()["id"] == second.json()["id"]
