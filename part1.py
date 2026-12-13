with open("static/index.html", "r", encoding="utf-8") as f:
    html = f.read()

idx1 = html.find('<style id="personal-radar-style">')
idx2 = html.find('</script>', idx1)
if idx1 != -1 and idx2 != -1:
    html = html[:idx1] + html[idx2 + 9:]

css = """<style id="personal-radar-style">
@media (max-width: 768px) {
  header { padding: 10px 12px !important; gap: 8px !important; }
  main { padding: 10px 12px !important; }
  table { display: block; overflow-x: auto; white-space: nowrap; }
}
#personal-cockpit {
  background: linear-gradient(145deg, #131b2e 0%, #0d1320 100%);
  border: 1px solid #2a3958; border-radius: 14px; padding: 14px 16px;
  margin-bottom: 16px; box-shadow: 0 8px 24px rgba(0,0,0,0.4);
}
.pc-top { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 10px; }
.pc-title { font-size: 12px; font-weight: 800; letter-spacing: .7px; text-transform: uppercase; color: #93c5fd; }
.pc-pills { display: flex; gap: 6px; margin-bottom: 10px; flex-wrap: wrap; }
.pc-pill { background: #161d2b; border: 1px solid #2b3852; color: #cbd5e1; padding: 4px 10px; border-radius: 8px; font-size: 11px; font-weight: 700; cursor: pointer; }
.pc-pill.active { background: #2563eb; border-color: #3b82f6; color: #fff; }
.pc-badge { padding: 5px 12px; border-radius: 999px; font-weight: 800; font-size: 11px; letter-spacing: .4px; }
.pc-go { background: rgba(34,197,94,0.18); color: #4ade80; border: 1px solid rgba(34,197,94,0.5); }
.pc-warn { background: rgba(245,158,11,0.18); color: #fbbf24; border: 1px solid rgba(245,158,11,0.5); }
.pc-stop { background: rgba(239,68,68,0.18); color: #f87171; border: 1px solid rgba(239,68,68,0.5); }
.pc-reason { font-size: 12.5px; color: #cbd5e1; margin-bottom: 12px; line-height: 1.45; }
.pc-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(148px, 1fr)); gap: 9px; }
.pc-box { background: rgba(11,14,20,0.72); border: 1px solid #232c3f; border-radius: 10px; padding: 10px 11px; }
.pc-box .k { font-size: 10px; text-transform: uppercase; color: #7d8aa5; letter-spacing: .5px; }
.pc-box .v { font-size: 14.5px; font-weight: 700; color: #f8fafc; margin-top: 3px; }
.pc-box .s { font-size: 11px; color: #94a3b8; margin-top: 3px; line-height: 1.35; }
.pc-tbar { display: flex; justify-content: space-between; align-items: center; margin-top: 10px; padding-top: 10px; border-top: 1px solid #1e293b; font-size: 12px; }
.pc-tbtns button { padding: 4px 9px; font-size: 11px; border-radius: 6px; margin-left: 4px; font-weight: 700; }
</style>
"""
html = html.replace("</head>", css + "</head>")
with open("static/index.html", "w", encoding="utf-8") as f:
    f.write(html)
print("PART 1 DONE")
