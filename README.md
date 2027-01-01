# SyncGenie

by Automategenie. *Real-Time Accounting. Zero Manual Effort.*

Real-time integration of ERPNext with accounting software. This version connects **TallyPrime**. For Frappe and ERPNext v15 and v16.

Tally is a trademark of Tally Solutions Pvt. Ltd. This app is not made or endorsed by them.

## What it does

| In ERPNext | In Tally | When |
|---|---|---|
| Customer, with all addresses, contacts, bank accounts, GSTIN and PAN | Ledger | On save |
| Supplier, with the same details | Ledger under Sundry Creditors | On save, or when its workflow reaches the approval state you choose |
| New item, with its unit, item group and HSN code | Stock item, unit, stock group | When the item is created. Later changes are not sent, except a new name. |
| Sales Invoice, credit note | Sales or Credit Note voucher | On submit, without a popup |
| Any other doctype you switch on | Its voucher or master | On submit or save |

**Add-ons**, switched on for each doctype by itself under **Doctypes**:

| Add-on | What it does |
|---|---|
| Cancel in Tally too | Cancelled in ERPNext: its voucher is cancelled in Tally |
| Delete in Tally too | Deleted in ERPNext: its voucher is removed from Tally |
| Change values before sending | Nothing is sent on submit. The **Sync** button opens a popup where the figures for Tally can be changed |

Without an add-on the voucher stays as it is in Tally, and Reconciliation shows the difference.

- **Connection by key**: a small program on the Tally computer connects to your site with a key. No VPN, open port or fixed address. A direct address, for example over Tailscale, works too.
- **Customers** go to every linked company, or only to the company of their **Lead** or **CRM Deal**: you choose.
- **Value matching** on Overview and Reconciliation: what ERPNext has, what Tally has, and the difference, by doctype.
- **Errors** shows only what did not reach Tally, by doctype, with the reason and a button to send it again. There are no error popups.
- The **Sync** button and the status beside it (Synced, Waiting, Not synced) are part of the app. No Client Script is needed.
- The app has one icon on the desk, **SyncGenie**. Everything else is inside, each on its own page: overview, document and bank reconciliation, activity, errors, doctypes, customize, setup, subscription, billing and about.
- **Search** (Ctrl K) finds documents, pages and settings.
- **Bank reconciliation** compares a bank account in ERPNext with its ledger in Tally, and matches the lines of a bank statement (Excel or CSV) with both. It only reads, and the statement is not kept.
- **Plans**, chosen under **Subscription**. The menu, the pages and the server open only what the plan includes:

  | | Economy, ₹1,999 a month | Premium, ₹4,999 a month |
  |---|---|---|
  | Sales invoices, credit notes, customers, suppliers and items | Yes | Yes |
  | Activity, alerts and document reconciliation | Yes | Yes |
  | Cancel, delete and change values | | Yes |
  | More doctypes: purchases, payments, journals, stock, orders | | Yes |
  | Customize: your own doctypes, field mapping, conditions | | Yes |
  | Bank reconciliation | | Yes |

  Without a plan, Overview and Setup are open and nothing goes to Tally. A site that already sent to Tally with an earlier version continues on Premium, without a bill.
- **The purchase is a demo**: no money moves and no payment details are asked. **Billing** shows the demo bills, and counts what was really sent to Tally. Plans and prices are in `syncgenie/billing.py`, what each plan opens is in `syncgenie/settings.py`.
- Everything is set on screen: the connection, companies, ledger names, what is sent, and drag-and-drop mapping for other documents.

Purchases, payments, journals, stock, orders and your own DocTypes are **Beta**: tested against a simulated Tally only, and off until you switch them on. Try each on a sample company first.

Once switched on, such a document goes to Tally when it is submitted. Its form also gets a **Sync** button with the status beside it, for documents submitted earlier or that failed, and it has its own box in Activity and Reconciliation. Purchases need **Suppliers** switched on, and the expense and input tax ledgers must exist in Tally: see **Ledgers**.

## Install

You need a bench with Frappe and ERPNext, and SSH access to the server.

### 1. Add the app to the bench

From a Git repository:

```bash
cd ~/frappe-bench
bench get-app git@github.com:<account>/syncgenie.git
```

A private repository needs a key on the server first. Run `ssh-keygen -t ed25519`, then add the text of `~/.ssh/id_ed25519.pub` in GitHub under the repository's **Settings > Deploy keys**. Read access is enough.

Or from the archive:

```bash
cd ~/frappe-bench
mkdir -p apps/syncgenie
tar -xzf ~/syncgenie-4.0.0.tar.gz -C apps/syncgenie --strip-components=1
./env/bin/pip install -e apps/syncgenie
grep -qx syncgenie sites/apps.txt || printf '\nsyncgenie\n' >> sites/apps.txt
bench build --app syncgenie
```

### 2. Install it on the site

```bash
bench --site <site> backup
bench --site <site> install-app syncgenie
bench --site <site> clear-cache
bench restart
```

### 3. Set it up

1. Open the site and click **SyncGenie** on the desk, or go to `/syncgenie`.
2. The app opens at once and asks nothing. When you are ready, open **Setup > Connection**: make a connection key and set up the connector on the Tally computer, or enter a direct address. **Setup > Setup guide** has every step for your case, also in [docs/SETUP_GUIDE.md](docs/SETUP_GUIDE.md).
3. Link your companies under **Setup > Link companies**, look at what is sent under **Doctypes**, then switch on **Live sync** under **Setup > Settings**. Nothing is sent before that.
4. Open **System check**. It tests the app on this server and the way to Tally, and says what to do where something is wrong.

## Move from the earlier app `tally_sync`, or from a `live_sync.py` in your own app

Both would send the same documents. So SyncGenie stays **paused** while `tally_sync` is installed, or while another app has `live_sync.handle` in its hooks, and cannot be switched on. In your own app, remove those lines from `hooks.py` instead of step 3.

1. Wait until nothing is waiting to be sent.
2. Install SyncGenie as above. It takes over the Tally address, companies and ledger names.
3. Remove the earlier app. The first command only shows what it would do:

   ```bash
   bench --site <site> uninstall-app tally_sync --dry-run
   bench --site <site> uninstall-app tally_sync
   bench restart
   ```

4. In SyncGenie, check **Link companies**, then switch on **Settings > Live sync**. At that moment it takes over the history and the list of invoices already in Tally, so none is sent twice, and switches off the earlier Sync script.
5. Open an invoice that was synced before. It must say **Synced**.

A Web Page that called `tally_sync.tally.dashboard.get_data` stops working. SyncGenie has that dashboard inside.

## Update

```bash
cd ~/frappe-bench
bench --site <site> backup
cd apps/syncgenie && git pull && cd ../..
bench --site <site> migrate
bench build --app syncgenie
bench restart
```

### From 3.x to 4.0

A site that already sends to Tally goes on as before: with its direct address, the popup, and cancel and delete in Tally. Change this when it suits you, under **Setup > Connection** and **Doctypes > Sales invoices**. On Economy, the add-ons are not included: invoices then go on submit.

## Who can do what

| Role | Access |
|---|---|
| Accounts User | Overview, reconciliation, activity, company status. Send again a failed document. |
| Accounts Manager | The same, and allow an invoice to be sent again |
| SyncGenie Manager, System Manager | Everything, with setup and technical details |

Company permissions of a user also apply here. Sending an invoice needs Submit permission on Sales Invoice.

## Rules it follows

- A company that is not linked gets nothing in Tally. The user is told.
- The end of the Tally name may change, so `ABC PVT LTD` also finds `ABC PVT LTD - FY 2027-28`.
- Drafts are never sent. An invoice is sent once, and that is stored permanently.
- An invoice never creates a customer. If the customer is not in Tally, the user is told to save the customer first. A missing item is created.
- A customer's ledger has the customer name, and the customer ID as alias. When that name is taken by another ledger, a new ledger gets the ID as its name.
- A new item goes to the company of the item, or to every company ticked under Doctypes > Items.
- A credit note for a whole invoice gets the figures that this invoice holds in Tally now. If Tally cannot be read, with the figures that were sent, and the popup says so. This can be switched off under Doctypes > Sales invoices.
- Tally gets one document at a time. With many users at once, the others wait their turn.
- If Tally is off or busy, its company is closed, or a ledger is missing, the invoice stays in a queue and goes by itself within 10 minutes of this being solved.
- If Tally's reply is lost, the app looks in Tally for the voucher before it sends again.
- On submit, the voucher has the amounts and the rounded total of ERPNext; an Additional Discount is already in the item amounts. In the popup the total is a full rupee: below 50 paise goes down, 50 and above goes up.
- Live sync can be paused in Settings. What is saved meanwhile is sent later.

Not supported: foreign currency invoices, batches and serial numbers, and changes made in Tally coming back to ERPNext.

## Security

The connection key is random and shown once. The site stores only its hash, and it works on one computer. The connector only makes outgoing connections to your site, and talks to Tally on its own computer. Use https.

Tally has no password on port 9000. Connect over a private network such as Tailscale or a VPN, and never open that port to the internet.

## Before you sell it

Set your support address in `pyproject.toml` and `syncgenie/hooks.py` (now `support@example.com`), and your terms in `license.txt`.

## Development

Neither command needs a bench or Tally:

- `python dev/sim.py` runs the app with sample data at `http://127.0.0.1:8770/syncgenie`. Add `--setup` to start without a connection.
- `python dev/test_app.py` and `python dev/test_addons.py` run the tests. On Windows the second one also runs the connector itself.

The Tally connector is in `syncgenie/tally/`. `engine.py`, `targets.py` and `templates.py` are for the mapped documents. The setup guide's text is in `public/js/guide.js`; `node dev/guide_md.js` writes it to `docs/`. `python dev/package.py` makes the archive.
