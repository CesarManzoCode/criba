"""Markdown reports of `run` (CONTRACT §3, §10, §13, §14).

`flaky-report.md` and `replay-report.md` are written in Spanish for an
engineer who does not read criba's code: what each figure means, one table
per flaky test with its evidence and links to the GitHub Actions jobs, the
cost, and the saving and escape totals with the escaped changes. Both are
pure functions of the JSON reports, so they are as deterministic as them.
"""

GITHUB = "https://github.com"

KIND_TEXT = {
    "retry_pass": "falla y pasa en el reintento interno del mismo job",
    "rerun_pass": "falla y pasa al re-ejecutar la misma ejecución",
    "same_commit": "falla y pasa en jobs distintos del mismo commit",
}

TOTALS_ROWS = (
    ("changes", "Cambios reproducidos"),
    ("baseline_ms", "Tiempo de pruebas sin selección (ms)"),
    ("saved_ms", "Tiempo de pruebas ahorrado (ms)"),
    ("saving_ratio", "Fracción ahorrada (`saving_ratio`)"),
    ("real_failures", "Fallas reales"),
    ("escaped_failures", "Fallas reales escapadas"),
    ("changes_with_real_failure", "Cambios con alguna falla real"),
    ("changes_with_escape", "Cambios con alguna falla escapada"),
    ("escape_rate", "Tasa de escape (`escape_rate`)"),
)


def cell(value) -> str:
    """A value safe inside a Markdown table cell."""
    if value is None:
        return "—"
    return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def code(value) -> str:
    """A value as inline code, safe inside a table cell."""
    if value is None:
        return "—"
    text = str(value).replace("|", "\\|").replace("\n", " ")
    return f"`` {text} ``" if "`" in text else f"`{text}`"


def job_url(repo: str, run_id: int, job_id: int) -> str:
    return f"{GITHUB}/{repo}/actions/runs/{run_id}/job/{job_id}"


def commit_url(repo: str, sha: str) -> str:
    return f"{GITHUB}/{repo}/commit/{sha}"


def minutes(ms: int) -> str:
    return f"{ms / 60000:.1f}".replace(".", ",") + " min"


def percent(ratio: float) -> str:
    return f"{ratio * 100:.2f}".replace(".", ",") + " %"


def _identity(entry: dict) -> tuple:
    return (entry["repo"], entry["unit"], entry["name"], entry["subtest"], entry["variant"])


def _result_text(o: dict) -> str:
    text = "pasa" if o["result"] == "pass" else "falla" if o["result"] == "fail" else o["result"]
    return f"{text} (inferido)" if o["inferred"] else text


def render_flaky(flaky_report: dict, cost_report: dict) -> str:
    """`flaky-report.md` from `flaky-report.json` and `cost-report.json`."""
    costs = {_identity(e): e for e in cost_report["per_test"]}
    totals = cost_report["totals"]
    flaky = flaky_report["flaky"]
    params = flaky_report["params"]
    out = [
        "# Pruebas intermitentes",
        "",
        f"Instantánea: `{flaky_report['snapshot_sha256']}` (SHA-256 de su `manifest.json`).",
        "",
        "## Qué es cada cifra",
        "",
        "- Una prueba es **intermitente** si, con el mismo código (mismo commit probado) y la misma variante de base de datos, "
        f"falló y pasó: al menos una inversión en {params['min_distinct_commits']} commit(s) distinto(s). "
        "Solo cuentan jobs completos: no cancelados, no arrastrados de un intento anterior, con log y resultados, "
        f"y sin falla masiva (más de {params['mass_failure_threshold']} fallas en el primer intento, que es infraestructura).",
        "- La identidad de una prueba es repositorio, unidad (paquete de Go o archivo de ExUnit), nombre, subprueba (o parámetros) y variante.",
        "- **Fallas** y **pases**: observaciones de la prueba en jobs completos de toda la instantánea.",
        "- **Commits con evidencia**: commits probados distintos donde se ve la inversión.",
        "- **Evidencia**: cada fila es una observación citada: ejecución, intento, job (con enlace a GitHub Actions), commit probado, "
        "variante, partición, intento interno de `mix test` (1, o 2 si es el reintento) y línea del log reducido de la instantánea. "
        "`inferido` significa que ExUnit no nombra los pases: se deduce porque la prueba falló y en el reintento o en otro job "
        "del mismo commit, variante y partición ya no aparece.",
        "- Tipos de evidencia: "
        + "; ".join(f"`{k}` = {v}" for k, v in KIND_TEXT.items())
        + ".",
        "- **Costo**: tiempo de CI gastado por la intermitencia. Un reintento interno cuesta lo que tardó el reintento; "
        "una re-ejecución cuesta la suma de duraciones de sus jobs de prueba. Cada costo se reparte en milisegundos enteros "
        "entre las pruebas que fallaron antes, y aquí se cuenta solo la parte de las intermitentes.",
        "",
        "## Resumen",
        "",
        "| Cifra | Valor |",
        "| --- | --- |",
        f"| Pruebas intermitentes | {len(flaky)} |",
        f"| Reintentos internos con alguna prueba intermitente | {totals['retries']} |",
        f"| Re-ejecuciones con alguna prueba intermitente | {totals['reruns']} |",
        f"| Tiempo de CI atribuido a la intermitencia (ms) | {totals['attributed_ms']} ({minutes(totals['attributed_ms'])}) |",
        f"| Minutos atribuidos (`attributed_minutes`) | {totals['attributed_minutes']} |",
        "",
    ]
    if flaky:
        out += [
            "| # | Repositorio | Unidad | Prueba | Subprueba | Variante | Fallas | Pases | Commits | Costo (ms) |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for n, entry in enumerate(flaky, 1):
            c = costs.get(_identity(entry), {})
            out.append(
                f"| {n} | {cell(entry['repo'])} | {code(entry['unit'])} | {code(entry['name'])} | {code(entry['subtest'])} "
                f"| {cell(entry['variant'])} | {entry['fail_count']} | {entry['pass_count']} | {entry['commits']} "
                f"| {c.get('attributed_ms', 0)} |"
            )
        out.append("")
    else:
        out += ["No hay pruebas intermitentes en esta instantánea.", ""]

    for n, entry in enumerate(flaky, 1):
        c = costs.get(_identity(entry), {"retries": 0, "reruns": 0, "attributed_ms": 0})
        title = entry["name"] if entry["subtest"] is None or entry["name"].endswith(f"/{entry['subtest']}") else f"{entry['name']} [{entry['subtest']}]"
        out += [
            f"## {n}. {title}",
            "",
            f"- Repositorio: `{entry['repo']}`; unidad: {code(entry['unit'])}; variante: `{entry['variant']}`; subprueba: {code(entry['subtest'])}.",
            f"- Fallas: {entry['fail_count']}; pases: {entry['pass_count']}; commits con evidencia: {entry['commits']}.",
            f"- Costo: {c['retries']} reintento(s) interno(s), {c['reruns']} re-ejecución(es), "
            f"{c['attributed_ms']} ms ({minutes(c['attributed_ms'])}) atribuidos.",
            "",
            "| Evidencia | Repositorio | Ejecución | Intento | Job | Commit | Variante | Partición | Intento interno | Resultado | Línea |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for e in entry["evidence"]:
            for o in e["observations"]:
                out.append(
                    f"| `{e['kind']}` | {cell(e['repo'])} | {o['run_id']} | {o['run_attempt']} "
                    f"| [{o['job_id']}]({job_url(e['repo'], o['run_id'], o['job_id'])}) "
                    f"| [`{e['tested_sha'][:12]}`]({commit_url(e['repo'], e['tested_sha'])}) | {cell(e['variant'])} "
                    f"| {cell(o['partition'])} | {o['retry_attempt']} | {_result_text(o)} | {o['log_line']} |"
                )
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


def _totals_table(totals: dict) -> list[str]:
    rows = ["| Cifra | Valor |", "| --- | --- |"]
    for key, label in TOTALS_ROWS:
        value = totals[key]
        if key.endswith("_ms"):
            shown = f"{value} ({minutes(value)})"
        elif key.endswith(("_ratio", "_rate")):
            shown = f"{value} ({percent(value)})"
        else:
            shown = str(value)
        rows.append(f"| {label} | {shown} |")
    return rows


def render_replay(replay_report: dict) -> str:
    """`replay-report.md` from `replay-report.json`."""
    totals = replay_report["totals"]
    escaped = [c for c in replay_report["changes"] if c["escaped"]]
    out = [
        "# Reproducción del historial con selección de pruebas",
        "",
        f"Instantánea: `{replay_report['snapshot_sha256']}` (SHA-256 de su `manifest.json`).",
        "",
        "## Qué es cada cifra",
        "",
        "- Un **cambio** es un commit probado de un repositorio. Se recorren en orden de su instante `t` (la creación de su "
        "primera ejecución) y, para cada uno, criba elige pruebas usando solo sus archivos cambiados (en un PR, también los de su "
        "base si aún no estaba verificada), un árbol del repositorio anterior a la ventana y los jobs terminados antes de `t`.",
        "- Un cambio **se reproduce** si el primer intento de su primera ejecución tiene jobs de prueba completos en cada variante; "
        "los demás se excluyen y se cuentan por motivo.",
        "- **Tiempo sin selección**: en Go, la suma de las duraciones de paquete que imprime `go test` en todos los jobs de ese "
        "intento; en ExUnit, la suma de los tiempos `Finished in` de todas las particiones.",
        "- **Tiempo ahorrado**: en Go, las duraciones de los paquetes no elegidos; en ExUnit, por variante, el tiempo de la suite "
        "por la fracción de archivos de prueba no elegidos (ExUnit no da tiempo por prueba).",
        "- **Falla real**: una prueba de nivel superior que en un cambio y una variante falla sin pasar nunca y no es intermitente en ninguna variante. "
        "**Escapa** si su unidad no fue elegida: la selección la habría dejado pasar.",
        "- **Tasa de escape**: cambios con alguna falla escapada entre cambios con alguna falla real.",
        "",
        "## Totales",
        "",
        *_totals_table(totals),
        "",
    ]
    by_repo = replay_report["by_repo"]
    for repo in sorted(by_repo):
        out += [f"### {repo}", "", *_totals_table(by_repo[repo]), ""]
    excluded = replay_report["excluded"]
    out += ["## Cambios excluidos", ""]
    if excluded:
        out += ["| Motivo | Cambios |", "| --- | --- |"]
        out += [f"| `{reason}` | {excluded[reason]} |" for reason in sorted(excluded)]
    else:
        out.append("Ninguno.")
    out += ["", "## Cambios con fallas escapadas", ""]
    if not escaped:
        out += ["Ningún cambio reproducido dejó escapar una falla real.", ""]
    for c in escaped:
        out += [
            f"### {c['repo']} [`{c['tested_sha'][:12]}`]({commit_url(c['repo'], c['tested_sha'])})",
            "",
            f"- Commit probado: `{c['tested_sha']}`; instante `t`: {c['t']}.",
            f"- Unidades elegidas: {c['selected']} de {c['universe']}; tiempo ahorrado: {c['saved_ms']} de {c['baseline_ms']} ms.",
            f"- Fallas reales: {len(c['real_failures'])}; escapadas: {len(c['escaped'])}.",
            "",
            "| Variante | Unidad | Prueba | Subprueba |",
            "| --- | --- | --- | --- |",
        ]
        out += [f"| {cell(k['variant'])} | {code(k['unit'])} | {code(k['name'])} | {code(k['subtest'])} |" for k in c["escaped"]]
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"
