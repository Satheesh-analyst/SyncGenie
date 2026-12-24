/* SyncGenie: the text of the setup guide. Shown on the Setup guide page, beside the first setup, and printed.
   dev/guide_md.js writes the same text to docs/SETUP_GUIDE.md. **bold** and [text](address) work.
   {server_ip} = this ERPNext server's Tailscale address, {tally_ip} = the address in Settings. */
(typeof window === "undefined" ? globalThis : window).TallyGuide = {
  intro: "How to connect ERPNext to TallyPrime, from start to finish. Parts 2 to 5 are done once by the person who looks after your computers. Allow about 30 minutes.",
  parts: [
    { key: "choose", title: "Choose how they connect", who: "Read first",
      steps: [
        { text: "**ERPNext and Tally are in the same office network.** Use the normal network address of the Tally computer. Skip parts 2 and 3." },
        { text: "**They are in different places, or ERPNext is on a cloud server.** Connect them with Tailscale, a private encrypted network. Do all parts." },
        { text: "**ERPNext is on a hosting plan where you cannot install programs**, such as a shared cloud plan. Tailscale cannot be installed there. Ask your hosting company for a private network (VPN), or move ERPNext to your own server." }],
      notes: ["**Never open port 9000 to the internet**, for example with port forwarding on a router. Tally has no password on it, so anyone could read and change your books.",
        "Tailscale's free plan is for non-commercial use. A business needs a paid plan: see [tailscale.com/pricing](https://tailscale.com/pricing)."] },
    { key: "server", title: "Tailscale on the ERPNext server", who: "On the ERPNext server (Linux), with administrator rights",
      steps: [
        { text: "Install Tailscale:", cmd: "curl -fsSL https://tailscale.com/install.sh | sh" },
        { text: "Create a key for this server. Open [Tailscale's Keys page](https://console.tailscale.com/admin/settings/keys) with your company's Tailscale account and choose **Generate auth key**. Leave **Reusable** and **Ephemeral** off. Copy the key: it is shown only once." },
        { text: "Connect the server with the key. Run this, paste the key and press Enter. The key is not shown, and it is not kept in the command history.", cmd: "read -rsp \"Key: \" K && sudo tailscale up --auth-key=\"$K\"; unset K" },
        { text: "See this server's Tailscale address. It starts with 100.", cmd: "tailscale ip" }],
      notes: ["**Treat the key like a password.** Do not send it in a chat or e-mail, and do not type it into SyncGenie. Whoever has it can join your private network."] },
    { key: "pc", title: "Tailscale on the Tally computer", who: "On the Windows computer where TallyPrime runs (Windows 10 or later)",
      steps: [
        { text: "Download Tailscale from [tailscale.com/download](https://tailscale.com/download) and install it." },
        { text: "Find the Tailscale icon near the clock. It may be behind the small arrow. Select **Log in** and use **the same account** in which you created the key." },
        { text: "Right-click the icon, then **Preferences > Run unattended**, and answer **Yes**. Without this, the connection ends when somebody signs out of Windows." },
        { text: "Open [the Machines page](https://console.tailscale.com/admin/machines). Both computers must be listed. Note the address of the Tally computer: you need it in part 6." },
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
    { key: "firewall", title: "Windows firewall", who: "On the Tally computer",
      steps: [
        { text: "Open **PowerShell as administrator** and allow only the ERPNext server on this port:", cmd: "New-NetFirewallRule -DisplayName \"Tally for ERPNext\" -Direction Inbound -Protocol TCP -LocalPort 9000 -RemoteAddress {server_ip} -Action Allow" },
        { text: "Did Windows ask earlier whether TallyPrime may use the network? That made a wider rule. Open **Windows Defender Firewall > Advanced settings > Inbound Rules** and switch off the rules named TallyPrime, so that only the new one counts." }] },
    { key: "address", title: "Enter the address", who: "In SyncGenie", form: true,
      steps: [{ text: "Type the address of the Tally computer. SyncGenie then checks every step on the way and tells you where it stops." }] },
    { key: "companies", title: "Link companies and choose documents", who: "In SyncGenie",
      steps: [
        { text: "Under **Link companies**, choose the Tally company for each ERPNext company. A company without a link sends nothing." },
        { text: "Under **Documents**, switch on what goes to Tally." },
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
        { text: "Look at the bell and at **Reconciliation** once a day." }] },
  ],
};
