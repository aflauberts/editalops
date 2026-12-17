"""Exportações do relatório: calendário (.ics) de prazos e checklist/riscos em CSV."""

from __future__ import annotations

import csv
import io
import re
from datetime import UTC, datetime, timedelta

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME = re.compile(r"^(\d{1,2}):(\d{2})")


def _ics_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def prazos_to_ics(prazos: list[dict], calendar_name: str = "EditalOps") -> str:
    """Gera iCalendar (RFC 5545). Prazos sem data explícita são ignorados."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//EditalOps//PT-BR", "CALSCALE:GREGORIAN",
        f"X-WR-CALNAME:{_ics_escape(calendar_name)}",
    ]
    for i, p in enumerate(prazos):
        data = (p.get("data") or "").strip()
        if not _DATE.match(data):
            continue
        day = data.replace("-", "")
        uid = f"editalops-{day}-{i}@local"
        lines += ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp}"]
        m = _TIME.match(p.get("hora") or "")
        if m:
            start = datetime.strptime(f"{data} {int(m.group(1)):02d}:{m.group(2)}", "%Y-%m-%d %H:%M")
            end = start + timedelta(hours=1)
            lines += [f"DTSTART;TZID=America/Sao_Paulo:{start:%Y%m%dT%H%M%S}",
                      f"DTEND;TZID=America/Sao_Paulo:{end:%Y%m%dT%H%M%S}"]
        else:
            nxt = (datetime.strptime(data, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y%m%d")
            lines += [f"DTSTART;VALUE=DATE:{day}", f"DTEND;VALUE=DATE:{nxt}"]
        lines.append(f"SUMMARY:{_ics_escape(p.get('evento', 'Prazo'))}")
        if p.get("descricao"):
            lines.append(f"DESCRIPTION:{_ics_escape(p['descricao'])}")
        lines += ["BEGIN:VALARM", "TRIGGER:-P1D", "ACTION:DISPLAY", "DESCRIPTION:Prazo do edital", "END:VALARM",
                  "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def report_to_csv(report: dict) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["tipo", "area", "titulo/descricao", "detalhe", "severidade", "probabilidade",
                "fundamento_legal", "recomendacao"])
    for r in report.get("riscos", []):
        w.writerow(["risco", r.get("area"), r.get("titulo"), r.get("descricao"), r.get("severidade"),
                    r.get("probabilidade"), r.get("fundamento_legal"), r.get("recomendacao")])
    for g in report.get("gap_analysis", []):
        detalhe = g.get("evidencia") or ""
        if g.get("valor_exigido") is not None:
            detalhe = f"exigido {g['valor_exigido']} / empresa {g.get('valor_empresa')} {g.get('unidade') or ''}".strip()
        w.writerow(["gap", g.get("area"), g.get("requisito"), detalhe, g.get("status"), "", "", g.get("acao")])
    for c in report.get("checklist", []):
        w.writerow(["requisito", c.get("area"), c.get("descricao"), c.get("documento"), "", "", "", ""])
    for p in report.get("prazos", []):
        w.writerow(["prazo", "", p.get("evento"), f"{p.get('data') or ''} {p.get('hora') or ''}".strip(),
                    "", "", "", p.get("descricao")])
    return buf.getvalue()
