// node dev/guide_md.js  ->  docs/SETUP_GUIDE.md, from the text the app shows
const fs = require("fs"), path = require("path"), root = path.join(__dirname, "..");
require(path.join(root, "syncgenie/public/js/guide.js"));
const fill = t => t.replace("{server_ip}", "<Tailscale address of the ERPNext server>");
const md = ["# Setup guide", TallyGuide.intro, ...TallyGuide.warnings.map(n => `> ${n}`), "The app shows this guide too, under **Setup guide**: only the parts you need, with this server's own values filled in.",
  "## Where does your Tally run?", TallyGuide.places.map(p => `- **${p.title}.** ${p.text}`).join("\n")];
TallyGuide.parts.forEach((p, n) => {
  md.push(`## ${n + 1}. ${p.title}`, `*${p.who.replace("<site>", "`<site>`")}*`);
  if (p.way) md.push(p.way === "key" ? "Only when you connect with a connection key." : "Only when you connect with a direct address.");
  if (p.only) md.push(`Needed only when Tally runs: ${p.only.map(k => TallyGuide.places.find(x => x.key === k).title.replace(/^O/, "o").replace(/^A/, "a")).join("; ")}.`);
  md.push(p.steps.map((s, i) => `${i + 1}. ${s.text}` + (s.cmd ? `\n\n   \`\`\`\n   ${fill(s.cmd)}\n   \`\`\`` : "")).join("\n"));
  (p.notes || []).forEach(n => md.push(`> ${n}`));
});
fs.mkdirSync(path.join(root, "docs"), { recursive: true });
fs.writeFileSync(path.join(root, "docs/SETUP_GUIDE.md"), md.join("\n\n") + "\n");
