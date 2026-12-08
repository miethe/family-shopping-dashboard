# Confetti LAN rollout

Before starting the API, set `HOUSEHOLD_OWNER_USER_ID` to the existing Confetti
account ID of the household administrator. Verify the ID against the account
record for the intended administrator. With the setting unset, account-link
approval, owner reveals and recipient preview are unavailable.

Apply the API migrations through `cf09_visibility_rollout`. Sign in as the
configured owner and open **People → Account links and viewer preview**.
Verify the account that represents each person, including the owner's own
account. Review each retained legacy claim before approving it. Remove an
incorrect claim and select the correct account.

An account with no person link is treated as a potential recipient for everyone.
It can see unassigned gifts, gifts already disclosed to all their recipients,
and its own recorded wish fields. An account with a retained claim can also
see its own recorded creations and purchases for other recipients. Its own
recipient gifts show only its recorded wish fields until disclosure.
Recipient-linked gifts can be absent from search, the closet, totals, and
related media. Older gifts may lack creator or buyer account provenance.
Removing a concealed wish removes it from its creator's view and preserves
the shared gift record.
Verify links in the same maintenance window. The owner can then use the
read-only preview to check the recipient's closet, totals, lists and notes
with that recipient's permissions.

The migration preserves explicit disclosures and automatically discloses
placements already marked **Given** to the person in that placement. Standalone
**Received** gifts can still be in hand. The owner can list their pending
recipient pairs at `GET /api/v1/gifts/legacy-reveal-candidates` and use the
explicit reveal action after checking delivery.

## Known gaps during the pilot

Gifts, gift envelopes and envelope placements are numbered in the order they are created, and
those numbers are sent to every household member's device. A hidden gift uses up a number, so a
person comparing the numbers they can see may notice that one is missing. Nothing hides this
yet. Replacing the numbers with random handles is planned as one release that changes the
server, the website and the phone app together.
