"""Shared presentation for the historical data and experiment workspaces."""
from importlib.resources import files


def research_page(name: str) -> str:
    templates = files("project_invest.api").joinpath("templates")
    page = templates.joinpath(name + ".html").read_text(encoding="utf-8")
    script = templates.joinpath("research.js").read_text(encoding="utf-8")
    return page.replace("<!-- styles -->", f"<style>{STYLE}</style>").replace(
        "<!-- shared script -->", f"<script>{script}</script>")

STYLE = """
:root{color-scheme:dark;font:16px/1.5 Inter,"Segoe UI",sans-serif;background:#0b1119;color:#edf2f8}
*{box-sizing:border-box}[hidden]{display:none!important}body{max-width:1150px;margin:auto;padding:0 32px 48px}
nav{display:flex;align-items:center;gap:20px;flex-wrap:wrap;padding:16px 0;border-bottom:1px solid #304052}
nav strong{margin-right:auto}a{color:#79ddc7}nav a{text-decoration:none;color:#b6c4d5}nav [aria-current]{color:#87edd2}
header{padding:30px 0 12px}h1,h2,h3,p{margin:0}h1{font-size:clamp(28px,4vw,44px);letter-spacing:-.035em}
h2{font-size:22px;letter-spacing:-.025em}h3,legend{font-size:16px;font-weight:650}
p{color:#b9c8d8;margin:.45rem 0 .9rem;max-width:80ch}section{padding:24px;background:#121d2a;border:1px solid #2c3e50;border-radius:14px;margin:16px 0}
fieldset{min-width:0;border:0;border-top:1px solid #334456;margin:16px 0;padding:12px 0 0}legend{padding-right:12px}
.controls,.grid,form.fields{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,170px),1fr));gap:12px 16px;align-items:end}
label{display:grid;min-width:0;gap:5px;color:#c6d4e4;font-weight:550;font-size:14px}.wide{grid-column:1/-1}
input,select,button{font:inherit;min-height:42px;border-radius:7px;padding:8px 11px}input,select{width:100%;min-width:0;border:1px solid #4b6077;background:#0c1521;color:inherit}
button{background:#1b2d3e;color:#e4eef7;border:1px solid #49617a;cursor:pointer;font-size:14px;font-weight:600}
button.primary{background:#87e1c6;color:#09241d;border-color:transparent}button:disabled{opacity:.5;cursor:default}
:focus-visible{outline:2px solid #87e1c6;outline-offset:3px}.section-head{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px;margin-bottom:14px}
details{margin-top:14px;border-top:1px solid #304052;padding-top:12px}summary{cursor:pointer;color:#b9d5e4}details[open]>summary{margin-bottom:10px}
.scroll{min-width:0;overflow:auto;max-height:360px}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:14px}
th,td{white-space:nowrap;text-align:right;padding:9px 12px;border-bottom:1px solid #2d4052}th{color:#a7b9ca;background:#152130;position:sticky;top:0}td:first-child,th:first-child{text-align:left}
svg{width:100%;height:clamp(125px,16vw,205px);background:#0d1722;border-radius:8px}
pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:400px;overflow:auto}
.entry{padding:12px 0;border-bottom:1px solid #314151;display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap}
.entry div{min-width:0;overflow-wrap:anywhere}.entry small{display:block;color:#b1c2d1}.actions{display:flex;gap:8px;flex-wrap:wrap}
figure{margin:12px 0}figcaption{font-size:14px;color:#b9c8d8;margin-bottom:5px}
.stats{margin:16px 0;display:flex;gap:18px 32px;flex-wrap:wrap}.stats div{min-width:7em}
.stats dt,small{color:#aebed0;font-size:13px}.stats dd{margin:1px 0;font-size:19px;font-variant-numeric:tabular-nums}
.notice{padding:12px 14px;border-left:3px solid #6b9ba9;background:#152433}.notice:empty,p:empty{display:none}
.actions{align-items:center}.actions p{margin:0}.controls+button,details+button,fieldset+button{margin-top:14px}
[role=status]{overflow-wrap:anywhere}.metrics{font-variant-numeric:tabular-nums;color:#bfe6d9}button:hover:enabled{filter:brightness(1.14)}
@media(max-width:640px){body{padding:0 14px 32px}nav{gap:12px;font-size:14px}header{padding:22px 0 4px}section{padding:16px}.controls,.grid,form.fields{grid-template-columns:1fr 1fr}.wide{grid-column:1/-1}}
@media(max-width:420px){.controls,.grid,form.fields{grid-template-columns:1fr}nav strong{width:100%}}
@media(min-width:641px){#experiment>.grid{grid-template-columns:minmax(0,1fr) minmax(0,2fr)}}
"""
