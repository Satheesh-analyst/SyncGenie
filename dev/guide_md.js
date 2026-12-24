// node dev/guide_md.js  ->  docs/SETUP_GUIDE.md, from the text the app shows
const fs = require("fs"), path = require("path"), root = path.join(__dirname, "..");
require(path.join(root, "tally_sync/public/js/guide.js"));
const fill = t => t.replace("{server_ip}", "<Tailscale address of the ERPNext server>");
const md = ["# Setup guide", TallyGuide.intro, "The app shows this guide too, under **Setup guide**, with this server's own values filled in."];
TallyGuide.parts.forEach((p, n) => {
  md.push(`## ${n + 1}. ${p.title}`, `*${p.who.replace("<site>", "`<site>`")}*`);
  md.push(p.steps.map((s, i) => `${i + 1}. ${s.text}` + (s.cmd ? `\n\n   \`\`\`\n   ${fill(s.cmd)}\n   \`\`\`` : "")).join("\n"));
  (p.notes || []).forEach(n => md.push(`> ${n}`));
});
fs.mkdirSync(path.join(root, "docs"), { recursive: true });
fs.writeFileSync(path.join(root, "docs/SETUP_GUIDE.md"), md.join("\n\n") + "\n");
