# Tally Sync

Live sync from ERPNext to TallyPrime, with reconciliation and activity. For Frappe and ERPNext v15 and v16.

Tally is a trademark of Tally Solutions Pvt. Ltd. This app is not made or endorsed by them.

## What it does

| In ERPNext | In Tally | When |
|---|---|---|
| Customer, with all addresses, contacts, bank accounts, GSTIN and PAN | Ledger | On save |
| Item, with its unit, item group and HSN code | Stock item, unit, stock group | When the item is created. Later changes are not sent. |
| Sales Invoice | Sales voucher | **Sync** button |
| Credit note (Sales Invoice with Is Return) | Credit Note voucher | **Sync** button |
| Cancel a synced invoice | Voucher is cancelled | On cancel |
| Delete a synced invoice | ERPNext asks: cancel or delete the voucher | Before the delete |

The Sync popup shows every item, tax row and the round off. Its figures can be edited, and only those figures go to Tally. The ERPNext document does not change.

Purchases, payments, journals, stock, orders and your own DocTypes can be added under **Documents > More documents** by dragging fields. These are **Beta**: tested against a simulated Tally only. All are off until you switch them on. Try each on a sample company first.

## Install

The ERPNext server must be able to reach the Tally computer, for example over Tailscale.

```bash
cd ~/frappe-bench
mkdir -p apps/tally_sync
tar -xzf ~/tally_sync-2.0.0.tar.gz -C apps/tally_sync --strip-components=1
./env/bin/pip install -e apps/tally_sync
grep -qx tally_sync sites/apps.txt || printf '\ntally_sync\n' >> sites/apps.txt
bench --site <site> install-app tally_sync
bench build --app tally_sync
bench restart
```

From a git repository, `bench get-app <address>` replaces the first four commands after `cd`.

Then open **Tally Sync** on the apps screen, or `/tally`. Setup has three steps: the Tally address, your companies, and what to send.

## Upgrade from the single-file version

Do this on a test site first.

```bash
cd ~/frappe-bench
bench --site <site> backup
cp -r apps/tally_sync ~/tally_sync_before_2.0
tar -xzf ~/tally_sync-2.0.0.tar.gz -C apps/tally_sync --strip-components=1
./env/bin/pip install -e apps/tally_sync
bench --site <site> migrate
bench build --app tally_sync
bench restart
```

`migrate` does the rest:

- Copies the Tally address, company links and ledger names from `site_config.json` into Settings.
- Copies history from the Error Log, and the list of invoices already in Tally, so none is sent twice.
- Switches off the old Sync Client Script on Sales Invoice, because the app has its own.

Error Logs that ERPNext already cleared cannot be copied. Before you press Sync on an old invoice, check it under Reconciliation.

A Web Page that uses `tally_sync.tally.dashboard.get_data` keeps working.

To go back: `rm -rf apps/tally_sync`, `cp -r ~/tally_sync_before_2.0 apps/tally_sync`, then migrate, build, restart, and enable the Client Script again. The old version does not know about invoices sent by the new one, so do not sync those again.

## In Tally

- Switch on the server: F1 > Settings > Connectivity, port 9000. Keep the company open.
- Port 9000 has no password. Reach it over a private network or VPN only, never the open internet.
- For ERPNext numbers on vouchers, set numbering of the Sales and Credit Note voucher types to Manual, or Automatic (Manual Override).
- Ledgers for sales, taxes and Round Off must exist. The app does not create them. **Ledgers > Check in Tally** lists what is missing.

## Who can do what

| Role | Access |
|---|---|
| Accounts User | Overview, reconciliation, activity, company status. Send again a failed document. |
| Accounts Manager | The same, and allow an invoice to be sent again |
| Tally Manager, System Manager | Everything, with setup and technical details |

Company permissions of a user also apply here. Sending an invoice needs Submit permission on Sales Invoice.

## Rules it follows

- A company that is not linked gets nothing in Tally. The user is told.
- The end of the Tally name may change, so `ABC PVT LTD` also finds `ABC PVT LTD - FY 2027-28`.
- Drafts are never sent. An invoice is sent once.
- An invoice never creates a customer. If the customer is not in Tally, the user is told to save the customer first.
- If Tally's reply is lost, the app first looks in Tally for the voucher before sending again.
- Tally gets one document at a time. With many users at once, the others wait their turn.
- If Tally is off or busy, its company is closed, or a ledger is missing, the invoice stays in a queue and goes by itself within 10 minutes of this being solved.
- The total is a full rupee: below 50 paise goes down, 50 and above goes up.
- The invoice's Additional Discount is not sent.
- Live sync can be paused in Settings. What is saved meanwhile is sent later.

Not supported: foreign currency invoices, batches and serial numbers, and changes made in Tally coming back to ERPNext.

## If something is not in Tally

1. Press the **bell** at the top right for the failed ones, or open **Overview**. Failed and waiting documents are listed with the reason and a button.
2. "Missing in Tally" under Reconciliation means the voucher was deleted in Tally. Choose **Allow sending again**, then press Sync on the invoice.
3. "Check in Tally" means the reply was lost. Press **Look in Tally**.

## Before you sell it

Set your name and support address in `pyproject.toml` and `tally_sync/hooks.py` (`Your Company`, `support@example.com`), and your terms in `license.txt`.

## Development

Neither command needs a bench or Tally:

- `python dev/sim.py` runs the app with sample data at `http://127.0.0.1:8770/tally`. Add `--setup` to start with the first setup.
- `python dev/test_app.py` runs the tests.

`tally/live_sync.py` sends customers, items and invoices. `engine.py`, `targets.py` and `templates.py` are for the mapped documents. `python dev/package.py` makes the archive.
