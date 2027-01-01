/* SyncGenie: the text of the setup guide. Shown on the Setup guide page, and printed.
   dev/guide_md.js writes the same text to docs/SETUP_GUIDE.md. **bold** and [text](address) work.
   {server_ip} = this ERPNext server's Tailscale address, {tally_ip} = the address in Settings. */
(typeof window === "undefined" ? globalThis : window).TallyGuide = {
  intro: "How to connect ERPNext to TallyPrime, from start to finish. Most of it is done once, by the person who looks after your computers. Allow about 15 minutes with a connection key, or 30 with a direct address.",
  // The answer decides which parts are shown.
  places: [
    { key: "Same network", title: "On a computer in our office, in the same network as ERPNext", text: "ERPNext runs on a server in the same office. They connect directly.", hint: "http://192.168.1.20:9000", address: "The network address of the Tally computer, for example 192.168.1.20, and the port, usually 9000." },
    { key: "Another place", title: "On a computer in our office, and ERPNext is somewhere else", text: "For example, ERPNext is on a cloud server. The most common case. They connect with Tailscale, a private network.", hint: "http://100.64.0.5:9000", address: "The Tailscale address of the Tally computer. It starts with 100. The port is usually 9000." },
    { key: "Own cloud server", title: "On our own cloud server (Windows)", text: "You rent a Windows server, for example at AWS or Azure, and can install programs on it. They connect with Tailscale.", hint: "http://100.64.0.5:9000", address: "The Tailscale address of the Windows server. It starts with 100. The port is usually 9000." },
    { key: "Hosted by a provider", title: "At a Tally hosting company", text: "You open Tally through a remote desktop, and a company looks after the server. This works only if they help: ask them first.", hint: "http://100.64.0.5:9000", address: "The private address your hosting company gives you, and the port, usually 9000." },
  ],
  warnings: ["**Never open port 9000 to the internet**, for example with port forwarding on a router. Tally has no password on it, so anyone could read and change your books.",
    "Tailscale's free plan is for non-commercial use. A business needs a paid plan: see [tailscale.com/pricing](https://tailscale.com/pricing)."],
  // way: "key" = only with a connection key, "direct" = only with a direct address, none = both
  parts: [
    { key: "provider", way: "direct", only: ["Hosted by a provider"], title: "Ask your Tally hosting company", who: "Send them these questions first",
      steps: [
        { text: "Can TallyPrime run with its server switched on, on port 9000?" },
        { text: "Can a private network connect the Tally server with our ERPNext server? Tailscale on both, or a VPN." },
        { text: "Does TallyPrime stay open, with our companies loaded, when nobody is signed in to the remote desktop?" }],
      notes: ["If the answer to one of these is no, SyncGenie cannot reach that Tally. Then TallyPrime has to run on a computer or cloud server of your own.",
        "If they agree, they do the next parts on their server. In this guide, their server is the Tally computer."] },
    { key: "server", way: "direct", only: ["Another place", "Own cloud server", "Hosted by a provider"], title: "Tailscale on the ERPNext server", who: "On the ERPNext server (Linux), with administrator rights",
      steps: [
        { text: "Install Tailscale:", cmd: "curl -fsSL https://tailscale.com/install.sh | sh" },
        { text: "Create a key for this server. Open [Tailscale's Keys page](https://console.tailscale.com/admin/settings/keys) with your company's Tailscale account and choose **Generate auth key**. Leave **Reusable** and **Ephemeral** off. Copy the key: it is shown only once." },
        { text: "Connect the server with the key. Run this, paste the key and press Enter. The key is not shown, and it is not kept in the command history.", cmd: "read -rsp \"Key: \" K && sudo tailscale up --auth-key=\"$K\"; unset K" },
        { text: "See this server's Tailscale address. It starts with 100.", cmd: "tailscale ip" }],
      notes: ["**Treat the key like a password.** Do not send it in a chat or e-mail, and do not type it into SyncGenie. Whoever has it can join your private network."] },
    { key: "pc", way: "direct", only: ["Another place", "Own cloud server", "Hosted by a provider"], title: "Tailscale on the Tally computer", who: "On the Windows computer or server where TallyPrime runs (Windows 10 or Windows Server 2016, or later)",
      steps: [
        { text: "Download Tailscale from [tailscale.com/download](https://tailscale.com/download) and install it." },
        { text: "Find the Tailscale icon near the clock. It may be behind the small arrow. Select **Log in** and use **the same account** in which you created the key." },
        { text: "Right-click the icon, then **Preferences > Run unattended**, and answer **Yes**. Without this, the connection ends when somebody signs out of Windows." },
        { text: "Open [the Machines page](https://console.tailscale.com/admin/machines). Both computers must be listed. Note the address of the Tally computer: you need it under **Enter the address**." },
        { text: "On the same page, open the menu at the end of each row and choose **Disable key expiry**, for both computers. Otherwise the connection stops after 180 days." },
        { text: "In the Windows power settings, set sleep to **Never** when plugged in." }] },
    { key: "tally", title: "TallyPrime", who: "In TallyPrime on that computer",
      steps: [
        { text: "Press **F1 (Help) > Settings > Connectivity** and open the Client/Server configuration. Set **TallyPrime acts as** to **Both** and the port to **9000**. The words differ a little between releases." },
        { text: "Close TallyPrime completely and open it again." },
        { text: "Open this address in a browser on the same computer. It must say that TallyPrime Server is running.", cmd: "http://localhost:9000" },
        { text: "Let your companies open by themselves: **F1 (Help) > Settings > Startup**, set **Load companies on startup** to **Yes** and choose the companies. Only open companies can receive documents." },
        { text: "Set the numbering of the **Sales** and **Credit Note** voucher types to **Manual**, or **Automatic (Manual Override)**, so vouchers get the ERPNext number." }],
      notes: ["Is the port off again after Tally was closed? Tally could not save the setting. Close it, right-click its icon, choose **Run as administrator**, set it once more, then open Tally normally."] },
    { key: "connector", way: "key", title: "Connection key and connector", who: "In SyncGenie, then on the Windows computer where TallyPrime runs",
      steps: [
        { text: "In SyncGenie, open **Setup > Connection**, choose **With a connection key** and press **Make a key**. Copy it: it is shown only once." },
        { text: "On the Tally computer, sign in to Windows as the user who works with Tally. Open SyncGenie in a browser there and download the connector from the same page." },
        { text: "Open **PowerShell** (not as administrator) and run the command that the page shows. It looks like this:", cmd: "powershell -ExecutionPolicy Bypass -File \"$env:USERPROFILE\\Downloads\\syncgenie_connector.ps1\" -Setup -Site https://your-site" },
        { text: "Paste the key when it asks, and press Enter. It is not shown. The page in SyncGenie then says **Connector is running**." },
        { text: "In the Windows power settings, set sleep to **Never** when plugged in." }],
      notes: ["**Treat the key like a password.** It works on one computer only: the first one that uses it. For another computer, or when somebody else has seen it, make a new key. The old one stops at once.",
        "The connector makes outgoing connections to your site only, and opens no port. It starts when that Windows user signs in. Its file connector.log is in %LOCALAPPDATA%\\SyncGenie.",
        "To remove it, run the same file there with **-Remove**, then delete the key in SyncGenie."] },
    { key: "firewall", way: "direct", title: "Windows firewall", who: "On the Tally computer",
      steps: [
        { text: "Open **PowerShell as administrator** and allow only the ERPNext server on this port:", cmd: "New-NetFirewallRule -DisplayName \"Tally for ERPNext\" -Direction Inbound -Protocol TCP -LocalPort 9000 -RemoteAddress {server_ip} -Action Allow" },
        { text: "Did Windows ask earlier whether TallyPrime may use the network? That made a wider rule. Open **Windows Defender Firewall > Advanced settings > Inbound Rules** and switch off the rules named TallyPrime, so that only the new one counts." }] },
    { key: "address", way: "direct", title: "Enter the address", who: "In SyncGenie", form: true,
      steps: [{ text: "Type the address of the Tally computer. SyncGenie then checks every step on the way and tells you where it stops." }] },
    { key: "companies", title: "Link companies and choose doctypes", who: "In SyncGenie",
      steps: [
        { text: "Under **Link companies**, choose the Tally company for each ERPNext company. A company without a link sends nothing." },
        { text: "Under **Doctypes**, switch on what goes to Tally. It is sent when it is saved or submitted. Cancel, delete and change values are add-ons: open a doctype to switch them on for it. With several companies, open **Items** there to choose the ones that get every new item." },
        { text: "Under **Ledgers**, press **Check in Tally**. Create the ledgers that are missing in Tally, or type the name Tally uses." },
        { text: "Send one small invoice to a test company first, and compare it in Tally." }] },
    { key: "install", title: "On the ERPNext server, if the System check asks for it", who: "On the ERPNext server, in the bench folder. Replace <site> with the name of your site.",
      steps: [
        { text: "Complete the app on this site:", cmd: "bench --site <site> migrate" },
        { text: "Switch on the 10-minute retry:", cmd: "bench --site <site> enable-scheduler" },
        { text: "Restart the background workers:", cmd: "bench restart" }] },
    { key: "daily", title: "Every day", who: "For everyone",
      steps: [
        { text: "Keep the Tally computer on, with TallyPrime and your companies open." },
        { text: "If Tally is closed, documents wait and are sent within 10 minutes of it being open again." },
        { text: "Look at **Errors** and **Reconciliation** once a day." }] },
  ],
};
