from editalops.exporters import prazos_to_ics, report_to_csv


def test_ics_has_events_only_for_dated_deadlines():
    ics = prazos_to_ics([
        {"evento": "Sessão pública", "data": "2027-01-28", "hora": "09:00"},
        {"evento": "Impugnação", "data": "2027-01-21", "descricao": "até 5 dias úteis; lei diz 3"},
        {"evento": "Recurso", "descricao": "3 dias úteis após a ata"},
    ])
    assert ics.count("BEGIN:VEVENT") == 2
    assert "DTSTART;TZID=America/Sao_Paulo:20270128T090000" in ics
    assert "DTSTART;VALUE=DATE:20270121" in ics
    assert "até 5 dias úteis\\; lei diz 3" in ics
    assert ics.endswith("END:VCALENDAR\r\n")


def test_csv_contains_all_sections():
    csv = report_to_csv({
        "riscos": [{"titulo": "Multa 40%", "severidade": "critica"}],
        "checklist": [{"descricao": "CNDT"}],
        "prazos": [{"evento": "Sessão", "data": "2027-01-28"}],
    })
    lines = csv.strip().splitlines()
    assert lines[0].startswith("tipo;area")
    assert [line.split(";")[0] for line in lines[1:]] == ["risco", "requisito", "prazo"]
