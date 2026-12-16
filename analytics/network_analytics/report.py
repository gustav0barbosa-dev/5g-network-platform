"""Tabelas de texto para o terminal."""

CUT_TITLES = {"type": "Por tipo", "severity": "Por severidade", "duration": "Por duração"}


def format_evaluation(result: dict, selected: str) -> str:
    detectors = result["detectors"]
    points = [
        [
            _mark(name, selected),
            _number(item["precision"]),
            _number(item["recall"]),
            _number(item["f1"]),
            _interval(item["f1_interval"]),
            _number(item["average_precision"]),
        ]
        for name, item in detectors.items()
    ]
    alerts = [
        [
            _mark(name, selected),
            f"{item['events_detected']}/{item['events']}",
            _minutes(item["median_delay_minutes"]),
            str(item["alerts"]),
            str(item["false_alerts"]),
            str(item["outage_only_alerts"]),
            _number(item["false_alerts_per_cell_day"]),
        ]
        for name, item in detectors.items()
    ]
    differences = [
        [pair, f"{item['difference']:+.3f}", _interval(item["interval"], "+.3f")]
        for pair, item in result["f1_differences"].items()
    ]
    lines = [
        f"{result['rows']} medições disponíveis, {result['event_rows']} em evento; "
        f"{result['cells']} células, {result['days']:.1f} dias",
        "",
        _table(["detector", "precision", "recall", "F1", "IC 95%", "AP"], points),
        "",
        _table(
            ["detector", "eventos", "atraso mediano", "alertas", "falsos", "só outage", "falsos/célula/dia"],
            alerts,
        ),
        "",
        "Diferença de F1, com as mesmas reamostras de células nos dois lados",
        _table(["comparação", "diferença", "IC 95%"], differences),
    ]
    for cut, title in CUT_TITLES.items():
        groups = {name: item["breakdown"][cut] for name, item in detectors.items()}
        lines += ["", f"{title}: eventos detectados (recall por medição)", _cut(groups)]
    chosen = detectors[selected]["breakdown"]["type_and_severity"]
    outage = result["outage"]
    lines += [
        "",
        f"Por tipo e severidade, {selected}: eventos detectados (recall por medição)",
        _cut({selected: chosen}),
        "",
        f"Outage (regra availability = 0): {outage['events_detected']}/{outage['events']} eventos, "
        f"atraso mediano {_minutes(outage['median_delay_minutes'])}, {outage['false_alerts']} alertas falsos",
        "",
        "* detector escolhido na validação",
    ]
    return "\n".join(lines)


def format_trials(trials: list[dict]) -> str:
    rows = []
    for trial in trials:
        parameters = [f"{k}={v}" for k, v in trial.items() if k not in ("detector", "validation_f1")]
        rows.append([trial["detector"], ", ".join(parameters) or "-", f"{trial['validation_f1']:.4f}"])
    return _table(["detector", "hiperparâmetros", "F1 validação"], rows)


def format_alert(alert: dict) -> str:
    lines = [
        f"{alert['cell_code']}  {alert['started_at']} a {alert['ended_at']}  "
        f"({alert['rule']}, pontuação máxima {alert['max_score']:.3f})"
    ]
    lines += [
        f"    {item['indicator']}: desvio {item['deviation']:+.2f}, "
        f"observado {item['observed']:g}, esperado {item['expected']:g}"
        for item in alert["explanation"]
    ]
    return "\n".join(lines)


def _cut(tables: dict[str, dict]) -> str:
    groups = next(iter(tables.values()))
    rows = [
        [group, str(content["events"])]
        + [f"{t[group]['events_detected']} ({_number(t[group]['row_recall'])})" for t in tables.values()]
        for group, content in groups.items()
    ]
    return _table(["", "eventos", *tables], rows)


def _table(header: list[str], rows: list[list[str]]) -> str:
    widths = [max(len(row[i]) for row in (header, *rows)) for i in range(len(header))]

    def line(cells: list[str]) -> str:
        padded = [text.rjust(width) for text, width in zip(cells, widths, strict=True)]
        return "  ".join([cells[0].ljust(widths[0]), *padded[1:]]).rstrip()

    return "\n".join([line(header), "  ".join("-" * width for width in widths), *map(line, rows)])


def _mark(name: str, selected: str) -> str:
    return f"{name} *" if name == selected else name


def _number(value: float | None) -> str:
    return "-" if value is None else f"{value:.3f}"


def _minutes(value: float | None) -> str:
    return "-" if value is None else f"{value:g} min"


def _interval(values: list[float], style: str = ".3f") -> str:
    return f"[{values[0]:{style}}, {values[1]:{style}}]"
