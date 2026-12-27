# Setup guide

How to connect ERPNext to TallyPrime, from start to finish. Most of it is done once, by the person who looks after your computers. Allow about 30 minutes.

> **Never open port 9000 to the internet**, for example with port forwarding on a router. Tally has no password on it, so anyone could read and change your books.

> Tailscale's free plan is for non-commercial use. A business needs a paid plan: see [tailscale.com/pricing](https://tailscale.com/pricing).

The app shows this guide too, under **Setup guide**: only the parts you need, with this server's own values filled in.

## Where does your Tally run?

- **On a computer in our office, in the same network as ERPNext.** ERPNext runs on a server in the same office. They connect directly.
- **On a computer in our office, and ERPNext is somewhere else.** For example, ERPNext is on a cloud server. The most common case. They connect with Tailscale, a private network.
- **On our own cloud server (Windows).** You rent a Windows server, for example at AWS or Azure, and can install programs on it. They connect with Tailscale.
- **At a Tally hosting company.** You open Tally through a remote desktop, and a company looks after the server. This works only if they help: ask them first.

## 1. Ask your Tally hosting company

*Send them these questions first*

Needed only when Tally runs: at a Tally hosting company.

1. Can TallyPrime run with its server switched on, on port 9000?
2. Can a private network connect the Tally server with our ERPNext server? Tailscale on both, or a VPN.
3. Does TallyPrime stay open, with our companies loaded, when nobody is signed in to the remote desktop?

> If the answer to one of these is no, SyncGenie cannot reach that Tally. Then TallyPrime has to run on a computer or cloud server of your own.

> If they agree, they do the next parts on their server. In this guide, their server is the Tally computer.

## 2. Tailscale on the ERPNext server

*On the ERPNext server (Linux), with administrator rights*

Needed only when Tally runs: on a computer in our office, and ERPNext is somewhere else; on our own cloud server (Windows); at a Tally hosting company.

1. Install Tailscale:

   ```
   curl -fsSL https://tailscale.com/install.sh | sh
   ```
2. Create a key for this server. Open [Tailscale's Keys page](https://console.tailscale.com/admin/settings/keys) with your company's Tailscale account and choose **Generate auth key**. Leave **Reusable** and **Ephemeral** off. Copy the key: it is shown only once.
3. Connect the server with the key. Run this, paste the key and press Enter. The key is not shown, and it is not kept in the command history.

   ```
   read -rsp "Key: " K && sudo tailscale up --auth-key="$K"; unset K
   ```
4. See this server's Tailscale address. It starts with 100.

   ```
   tailscale ip
   ```

> **Treat the key like a password.** Do not send it in a chat or e-mail, and do not type it into SyncGenie. Whoever has it can join your private network.

## 3. Tailscale on the Tally computer

*On the Windows computer or server where TallyPrime runs (Windows 10 or Windows Server 2016, or later)*

Needed only when Tally runs: on a computer in our office, and ERPNext is somewhere else; on our own cloud server (Windows); at a Tally hosting company.

1. Download Tailscale from [tailscale.com/download](https://tailscale.com/download) and install it.
2. Find the Tailscale icon near the clock. It may be behind the small arrow. Select **Log in** and use **the same account** in which you created the key.
3. Right-click the icon, then **Preferences > Run unattended**, and answer **Yes**. Without this, the connection ends when somebody signs out of Windows.
4. Open [the Machines page](https://console.tailscale.com/admin/machines). Both computers must be listed. Note the address of the Tally computer: you need it under **Enter the address**.
5. On the same page, open the menu at the end of each row and choose **Disable key expiry**, for both computers. Otherwise the connection stops after 180 days.
6. In the Windows power settings, set sleep to **Never** when plugged in.

## 4. TallyPrime

*In TallyPrime on that computer*

1. Press **F1 (Help) > Settings > Connectivity** and open the Client/Server configuration. Set **TallyPrime acts as** to **Both** and the port to **9000**. The words differ a little between releases.
2. Close TallyPrime completely and open it again.
3. Open this address in a browser on the same computer. It must say that TallyPrime Server is running.

   ```
   http://localhost:9000
   ```
4. Let your companies open by themselves: **F1 (Help) > Settings > Startup**, set **Load companies on startup** to **Yes** and choose the companies. Only open companies can receive documents.
5. Set the numbering of the **Sales** and **Credit Note** voucher types to **Manual**, or **Automatic (Manual Override)**, so vouchers get the ERPNext number.

> Is the port off again after Tally was closed? Tally could not save the setting. Close it, right-click its icon, choose **Run as administrator**, set it once more, then open Tally normally.

## 5. Windows firewall

*On the Tally computer*

1. Open **PowerShell as administrator** and allow only the ERPNext server on this port:

   ```
   New-NetFirewallRule -DisplayName "Tally for ERPNext" -Direction Inbound -Protocol TCP -LocalPort 9000 -RemoteAddress <Tailscale address of the ERPNext server> -Action Allow
   ```
2. Did Windows ask earlier whether TallyPrime may use the network? That made a wider rule. Open **Windows Defender Firewall > Advanced settings > Inbound Rules** and switch off the rules named TallyPrime, so that only the new one counts.

## 6. Enter the address

*In SyncGenie*

1. Type the address of the Tally computer. SyncGenie then checks every step on the way and tells you where it stops.

## 7. Link companies and choose doctypes

*In SyncGenie*

1. Under **Link companies**, choose the Tally company for each ERPNext company. A company without a link sends nothing.
2. Under **Doctypes**, switch on what goes to Tally. With several companies, open **Items** there to choose the ones that get every new item.
3. Under **Ledgers**, press **Check in Tally**. Create the ledgers that are missing in Tally, or type the name Tally uses.
4. Send one small invoice to a test company first, and compare it in Tally.

## 8. On the ERPNext server, if the System check asks for it

*On the ERPNext server, in the bench folder. Replace `<site>` with the name of your site.*

1. Complete the app on this site:

   ```
   bench --site <site> migrate
   ```
2. Switch on the 10-minute retry:

   ```
   bench --site <site> enable-scheduler
   ```
3. Restart the background workers:

   ```
   bench restart
   ```

## 9. Every day

*For everyone*

1. Keep the Tally computer on, with TallyPrime and your companies open.
2. If Tally is closed, documents wait and are sent within 10 minutes of it being open again.
3. Look at the bell and at **Reconciliation** once a day.
