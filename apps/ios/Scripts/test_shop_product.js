const { readFileSync } = require("node:fs");
const { test } = require("node:test");
const { deepStrictEqual } = require("node:assert/strict");
const { runInNewContext } = require("node:vm");
const { join } = require("node:path");

const source = readFileSync(join(__dirname, "../ShareIdea/ShopProduct.js"), "utf8");
const page = "https://cloud-cart.example/gifts/blocks";

function extract({ blocks = [], meta = {}, title = "" } = {}) {
    const document = {
        title,
        location: { href: page },
        baseURI: page,
        querySelectorAll: () => blocks.map(textContent => ({ textContent })),
        querySelector: selector => {
            const property = selector.match(/^meta\[property="([^"]+)"\]$/)?.[1];
            return meta[property] ? { content: meta[property] } : null;
        }
    };
    let fields;
    const sandbox = { URL, document, finish: data => { fields = { ...data }; } };
    runInNewContext(source + "\nExtensionPreprocessingJS.run({completionFunction: finish});", sandbox);
    return fields;
}

test("Product in a JSON-LD graph wins over conflicting Open Graph fields", () => {
    const product = {
        "@type": ["Thing", "https://schema.org/Product"],
        name: "Rainbow building blocks",
        image: [{ contentUrl: "/pictures/blocks.png" }],
        offers: [{ "@type": "Offer", price: 0, priceCurrency: "USD" }]
    };
    deepStrictEqual(extract({
        blocks: ["malformed", JSON.stringify({ "@graph": [{ "@type": "Organization" }, product] })],
        meta: { "og:title": "Cloud Cart", "og:image": "/logo.png", "product:price:amount": "31.00" }
    }), {
        url: page, title: "Rainbow building blocks", image: "https://cloud-cart.example/pictures/blocks.png",
        price: "0", currency: "USD"
    });
});

test("Open Graph supplies the picture, currency, and price with no Product", () => {
    deepStrictEqual(extract({
        title: "Catalog",
        meta: { "og:title": "Garden kite", "og:image": "kite.png", "product:price:amount": "24.99",
            "product:price:currency": "usd" }
    }), {
        url: page, title: "Garden kite", image: "https://cloud-cart.example/gifts/kite.png",
        price: "24.99", currency: "USD"
    });
});

test("A page with no metadata supplies only its link", () => {
    deepStrictEqual(extract(), { url: page });
});

test("Document title is the fallback and unsafe image schemes are ignored", () => {
    deepStrictEqual(extract({ title: "Paper kite", meta: { "og:image": "file:///private/kite.png" } }),
        { url: page, title: "Paper kite" });
});
