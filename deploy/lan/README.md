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

Before approval, a signed-in account can see its own recorded creations and
purchases, unassigned gifts, and gifts already disclosed to all their
recipients. An unverified account is treated as a potential recipient for
every person. Recipient-linked gifts without trusted account provenance or
a matching disclosure can be absent from search, the closet, totals, and
related media. Older gifts may lack creator or buyer account provenance.
Verify links in the same maintenance window. The owner can then use the
read-only preview to check the recipient's closet, totals, lists and notes
with that recipient's permissions.

The migration preserves explicit disclosures and creates recipient-specific
disclosures for placements already marked **Given** and standalone gifts
recorded as **Received**. **In hand** and **Wrapped** do not count as given.
After rollout, use the explicit reveal action to disclose a gift.
