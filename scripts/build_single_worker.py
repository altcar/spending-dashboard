"""Produce one self-contained Worker module (code + dashboard + data)."""

from pathlib import Path
import json

ROOT = Path(__file__).resolve().parent.parent
html = (ROOT / "worker" / "src" / "dashboard.html").read_text(encoding="utf-8")
payload = (ROOT / "worker" / "src" / "payload.txt").read_text(encoding="utf-8")

code = f"""const dashboard = {json.dumps(html, ensure_ascii=False)};
const payloadText = {json.dumps(payload, ensure_ascii=False)};
const DATA = JSON.parse(payloadText);
const HTML = dashboard.replace("__DATA__", JSON.stringify(DATA).replace(/</g, "\\\\u003c"));

export default {{
  async fetch(request) {{
    const url = new URL(request.url);
    if (url.pathname === "/api/data") {{
      return new Response(JSON.stringify(DATA), {{
        headers: {{ "content-type": "application/json; charset=utf-8", "cache-control": "public, max-age=60" }},
      }});
    }}
    if (url.pathname === "/api/health") {{
      return Response.json({{ ok: true, generated_at: DATA.generated_at, transactions: DATA.transactions.length }});
    }}
    return new Response(HTML, {{
      headers: {{ "content-type": "text/html; charset=utf-8", "cache-control": "public, max-age=60" }},
    }});
  }},
}};
"""

out = ROOT / "worker" / "dist_single" / "index.js"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(code, encoding="utf-8")
print(f"Wrote {out} ({out.stat().st_size:,} bytes)")
