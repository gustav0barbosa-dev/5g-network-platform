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


def format_classifier_trials(trials: list[dict], selected: str, chosen: dict[str, dict]) -> str:
    rows = []
    for trial in trials:
        parameters = ", ".join(f"{k}={v}" for k, v in trial["parameters"].items()) or "-"
        f1 = trial["validation_macro_f1"]
        mark = " *" if trial["name"] == selected and _same(trial, chosen[trial["name"]]) else ""
        rows.append(
            [
                trial["name"] + mark,
                trial["structure"],
                parameters,
                f"{f1['confirmation']:.4f}",
                f"{f1['final']:.4f}",
                f"{(f1['confirmation'] + f1['final']) / 2:.4f}",
            ]
        )
    return _table(["abordagem", "estrutura", "hiperparâmetros", "confirmation", "final", "média"], rows)


def _same(trial: dict, chosen: dict) -> bool:
    return trial["structure"] == chosen["structure"] and trial["parameters"] == chosen["parameters"]


def format_classification(result: dict, risk: dict, selected: str) -> str:
    lines = [
        f"{result['alerts']} alertas rotulados "
        f"({result['real_alerts']} reais, {result['false_alerts']} falsos); "
        f"{result['cells']} células, {result['days']:.1f} dias",
    ]
    for stage in ("confirmation", "final"):
        rows = []
        for name, stages in result["approaches"].items():
            item = stages[stage]
            rows.append(
                [
                    _mark(name, selected),
                    f"{item['macro_f1']:.3f}",
                    _interval(item["macro_f1_interval"]),
                    _number(item["real_correct_type"]),
                    _number(item["real_kept"]),
                    _interval(item["real_kept_interval"]),
                    _number(item["false_discarded"]),
                    _interval(item["false_discarded_interval"]),
                    f"{item['events_lost']['lost']}/{item['events_lost']['detected_before']}",
                    f"{item['false_alerts_per_cell_day']['before']:.3f} → "
                    f"{item['false_alerts_per_cell_day']['after']:.3f}",
                ]
            )
        header = [
            "abordagem", "F1 macro", "IC 95%", "tipo certo", "reais mantidos", "IC 95%",
            "falsos descartados", "IC 95%", "eventos perdidos", "falsos/célula/dia",
        ]  # fmt: skip
        lines += ["", f"Momento {stage}", _table(header, rows)]
        f1_rows = [
            [_mark(name, selected), *(f"{value:.3f}" for value in stages[stage]["f1"].values())]
            for name, stages in result["approaches"].items()
        ]
        classes = list(next(iter(result["approaches"].values()))[stage]["f1"])
        lines += ["", "F1 por classe", _table(["abordagem", *classes], f1_rows)]
        chosen = result["approaches"][selected][stage]
        matrix = chosen["confusion"]["rows_are_labels"]
        names = chosen["confusion"]["classes"]
        lines += [
            "",
            f"Matriz de confusão, {selected} (linhas: rótulo; colunas: previsto)",
            _table(["", *names], [[names[i], *map(str, row)] for i, row in enumerate(matrix)]),
        ]
        for cut, title in (("by_severity", "severidade"), ("by_duration", "duração")):
            rows = [
                [group, str(g["alerts"]), str(g["kept"]), str(g["correct_type"])]
                for group, g in chosen[cut].items()
            ]
            lines += [
                "",
                f"Alertas reais por {title}, {selected}",
                _table(["", "alertas", "mantidos", "tipo certo"], rows),
            ]
    lines += [
        "",
        "Risco no momento final (política fixa, sem ajuste)",
        f"Spearman entre score e severidade injetada: {_number(risk['spearman_score_severity'])} "
        f"({risk['real_alerts_used']} alertas reais)",
        _table(
            ["faixa", "reais", "falsos"],
            [[band, str(v["real"]), str(v["false"])] for band, v in risk["bands"].items()],
        ),
        f"Dos 20 alertas de maior risco, {risk['top20_real']} são reais",
        "",
        "* abordagem escolhida na validação",
    ]
    return "\n".join(lines)
