"""Diagnose the compiler V2 stages (CLASSIFY, EXTRACT, ENRICH, OMISSION) one stage at a time, without the UI.

DEFAULT IS OFFLINE: a deterministic stand-in "model" (app/policy/v2/offline.py, not an LLM) answers from the synthetic fixture
tests/fixtures/synthetic_v2_policy.md. No network, no .env, no AWS. Use it to see batches, call counts and the ledger.

LIVE (owner only): add --live. This sends the policy text to Amazon Bedrock with the models of backend/.env and costs money.
Raw answers are saved to data/diagnose/ (git-ignored; contains policy text, do not share).

Examples (run from backend):
  python -m app.cli.diagnose_compile                                       # offline, fixture, all stages
  python -m app.cli.diagnose_compile --stage classify                      # stop after CLASSIFY
  python -m app.cli.diagnose_compile --file path\\to\\policy.md             # offline replay of your own file
  python -m app.cli.diagnose_compile --version-id 1 --through 2 --live --no-retry
        # replay the sections of the old batches 1-2 (v1 batching, e.g. sec-2..13), one attempt per batch, real Bedrock
  python -m app.cli.diagnose_compile --file x.md --units sec-2..sec-13     # a section range; also U000010..U000050 or sec-4,sec-7
  python -m app.cli.diagnose_compile --pipeline v1 --live --through 2      # the old v1 EXTRACT diagnosis (live only)

--no-retry: one attempt per batch, first model only, no batch splitting, no transient retry (like the old diagnose).
"""
import argparse
import copy
import json
import math
import re
import sys
import time
from dataclasses import replace
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
OUT = BACKEND.parent / "data" / "diagnose"
FIXTURE = BACKEND / "tests" / "fixtures" / "synthetic_v2_policy.md"


def load_markdown(args):
    if args.file:
        return Path(args.file).read_text(encoding="utf-8-sig"), f"file {Path(args.file).name}"
    if args.version_id or args.pipeline == "v1":
        from app.envfile import load_env

        load_env()
        from app.db import connect

        with connect() as db:
            if args.version_id:
                row = db.execute("SELECT id, source_markdown FROM policy_versions WHERE id = %s", (args.version_id,)).fetchone()
            else:
                row = db.execute("SELECT id, source_markdown FROM policy_versions WHERE source_markdown IS NOT NULL "
                                 "ORDER BY id DESC LIMIT 1").fetchone()
        if not row or not row["source_markdown"]:
            sys.exit("Markdown sumber tidak ditemukan.")
        return row["source_markdown"], f"policy_versions.id = {row['id']}"
    return FIXTURE.read_text(encoding="utf-8"), "fixture sintetis (tests/fixtures/synthetic_v2_policy.md)"


def parse_units_spec(inventory, spec):
    """--units: 'sec-2..sec-13', 'sec-4,sec-7', 'U000010..U000050' (comma separated, mixed)."""
    keys = set()
    for part in (item.strip() for item in spec.split(",") if item.strip()):
        match = re.fullmatch(r"sec-(\d+)(?:\.\.sec-(\d+))?", part)
        if match:
            low, high = int(match.group(1)), int(match.group(2) or match.group(1))
            keys |= {u.unit_key for u in inventory.units if low <= int(u.section_id[4:]) <= high}
            continue
        match = re.fullmatch(r"U(\d{6})(?:\.\.U(\d{6}))?", part)
        if match:
            low, high = int(match.group(1)), int(match.group(2) or match.group(1))
            keys |= {u.unit_key for u in inventory.units if low <= u.ordinal <= high}
            continue
        sys.exit(f"--units tidak dikenal: {part!r} (pakai sec-2..sec-13, sec-4 atau U000010..U000050)")
    if not keys:
        sys.exit("--units tidak cocok dengan unit apa pun")
    return keys


def sections_of_old_batches(src, count):
    """Sections of the first `count` batches of the v1 batching (what the old diagnose replayed)."""
    from app.policy.bedrock.extractor import make_batches

    return {section_id for batch in make_batches(src)[:count] for section_id in batch}


class RecordingClient:
    """Live mode only: wraps the real client and saves every raw answer for reading failures."""

    def __init__(self, client, directory):
        self.client, self.directory, self.count = client, directory, 0
        directory.mkdir(exist_ok=True)

    def converse(self, model_id, system, messages, schema_text, schema_name, description, max_tokens=None):
        reply = self.client.converse(model_id, system, messages, schema_text, schema_name, description, max_tokens=max_tokens)
        self.count += 1
        safe = model_id.replace(":", "_").replace("/", "_")
        (self.directory / f"v2_{self.count:03d}_{schema_name}_{safe}.json").write_text(reply["text"] or "", encoding="utf-8")
        return reply


def estimate_calls(inventory, ledger, rules, settings, sections):
    """Calls for a document of `sections` sections, scaled from this document (a rough planning number, not a promise)."""
    have = len({u.section_id for u in inventory.units if u.is_target}) or 1
    factor = sections / have
    targets = len(inventory.targets())
    to_extract = sum(1 for e in ledger.entries.values() if e.label in ("REQUIREMENT", "MIXED", "UNCERTAIN")) or targets // 2
    meaningful = sum(1 for u in inventory.units if not u.structural)
    return {
        "sections_basis": have, "scale": round(factor, 1), "units_meaningful": round(meaningful * factor),
        "CLASSIFY": math.ceil(targets * factor / settings.classify_units),
        "EXTRACT": math.ceil(to_extract * factor / settings.extract_units),
        "ENRICH": math.ceil(rules * factor / settings.enrich_batch_size),
        "OMISSION": math.ceil(meaningful * factor / settings.omission_units),
    }


def final_view(pipeline, stages, scope):
    """(ledger, finalized): a COPY of the ledger with the omission findings and the closing rules applied, as run() does.

    Only when every stage ran. Otherwise the ledger is shown as it is, and the report says it is not final.
    The pipeline itself is not touched.
    """
    ledger = copy.deepcopy(pipeline.ledger)
    omission = stages["omission"]
    if omission is None:
        return ledger, False
    in_scope = lambda key: scope is None or key in scope
    complete = not pipeline.budget_hit and all(k in omission.checked for k, e in ledger.entries.items()
                                               if e.independent_check and in_scope(k))
    ledger.mark_checked(omission.checked)
    ledger.add_findings(omission.findings)
    ledger.finalize(complete)
    return ledger, True


def scoped_counts(ledger, scope):
    from app.policy.v2.assemble import STATES

    entries = {k: e for k, e in ledger.entries.items() if scope is None or k in scope}
    by_state = {state: 0 for state in STATES}
    for entry in entries.values():
        by_state[entry.state] += 1
    return {"inventory": len(entries), "meaningful": len(entries) - by_state["STRUCTURAL"],
            "classified": sum(1 for e in entries.values() if e.label is not None), "linked": by_state["RULE_LINKED"],
            "unresolved": by_state["UNRESOLVED"] + by_state["UNCLASSIFIED"], "by_state": by_state,
            "cue_not_requirement": sum(1 for e in entries.values() if e.independent_check)}, entries


def percentile(values, fraction):
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(fraction * len(ordered)) - 1))]


def cue_words(text):
    from app.policy.shared.assemble import OBLIGATION_WORDS

    return sorted({match.group(0).lower() for match in OBLIGATION_WORDS.finditer(text)})


def print_details(args, pipeline, stages, view=None, scope=None):
    """Only keys, states, codes and short model-written requirement summaries: never unit text or anchors."""
    inventory, extract = pipeline.inventory, stages["extract"]
    ledger = view[0] if view else pipeline.ledger
    enrich = stages["enrich"]
    if args.list_rules and extract is not None:
        print("\ndaftar rule (kunci, unit primary, obligation, evaluasi, requirement ringkas):")
        for rule in extract.rules:
            evaluation = enrich.accepted[rule.key].evaluation_type if enrich is not None and rule.key in enrich.accepted else "-"
            print(f"  {rule.key:<22} {','.join(rule.primary_keys):<24} {rule.obligation:<8} {evaluation:<13} {rule.requirement[:100]}")
        multi = [r.key for r in extract.rules if len(r.primary_keys) > 1]
        per_unit = {}
        for rule in extract.rules:
            for key in rule.primary_keys:
                per_unit[key] = per_unit.get(key, 0) + 1
        print(f"  unit dengan lebih dari satu rule: {sorted(k for k, n in per_unit.items() if n > 1) or '-'}; "
              f"rule dengan beberapa unit primary: {multi or '-'}")
    if args.list_gaps:
        print("\nunit ber-kata-kewajiban yang BUKAN rule (kunci, section, kind, state, label/reason, kata kunci terdeteksi)"
              + (f"; hanya {len(scope)} unit dalam cakupan, unit di luar cakupan tidak dihitung" if scope is not None else "") + ":")
        shown = 0
        for key, entry in ledger.entries.items():
            unit = inventory.get(key)
            if (scope is not None and key not in scope) or unit.structural or not unit.cue or entry.state in ("RULE_LINKED",):
                continue
            print(f"  {key} {unit.section_id:<7} {unit.kind:<11} {entry.state:<24} {entry.label}/{entry.reason} {cue_words(unit.text)}")
            shown += 1
        if not shown:
            print("  (tidak ada)")
    if args.probe:
        print("\nprobe kata kunci (hanya kunci dan metadata):")
        for word in [w.strip() for w in args.probe.split(",") if w.strip()]:
            needle = word.lower()
            hits = [u for u in inventory.units if needle in u.text.lower()]
            rules = [r for r in (extract.rules if extract is not None else []) if needle in r.requirement.lower()]
            print(f"  [{len(word.split())} kata] unit cocok: {[(u.unit_key, ledger.entries[u.unit_key].state) for u in hits[:8]] or '-'}; "
                  f"rule cocok (requirement): "
                  f"{[(r.key, enrich.accepted[r.key].evaluation_type if enrich is not None and r.key in enrich.accepted else '-') for r in rules[:8]] or '-'}")


def write_checkpoint(args, pipeline, stages, mode):
    """TIDAK LENGKAP: everything needed to read the partial run later. The file contains policy text (git-ignored folder)."""
    OUT.mkdir(exist_ok=True)
    extract, enrich = stages["extract"], stages["enrich"]
    usage = pipeline.usage_summary()
    data = {
        "complete": False, "mode": mode, "budget_hit": pipeline.budget_hit, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "stages_done": {"classify": stages["classify"] is not None, "extract": extract is not None,
                        "enrich": enrich is not None, "omission": stages["omission"] is not None},
        "batches": pipeline.batch_log, "metrics": usage["by_stage"], "totals": usage["totals"],
        "physical_requests": pipeline.requests, "notes": pipeline.notes, "stopped_signatures": pipeline.stopped_signatures,
        "accepted_rules": [{"key": r.key, "units": list(r.primary_keys), "obligation": r.obligation, "requirement": r.requirement,
                            "links": [l.to_dict() for l in r.primary]} for r in (extract.rules if extract else [])],
        "rejected_items": extract.rejected_log if extract else [],
        "enrich_accepted": sorted(enrich.accepted) if enrich else [],
        "ledger": pipeline.ledger.to_report(), "ledger_counts": pipeline.ledger.counts(),
    }
    path = OUT / f"checkpoint_{time.strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def print_report(args, pipeline, stages, seconds, mode, scope=None, view=None):
    inventory = pipeline.inventory
    ledger, finalized = view if view else (pipeline.ledger, False)
    usage = pipeline.usage_summary()
    counts, entries = scoped_counts(ledger, scope)
    outside = len(inventory.units) - len(entries)
    print(f"\n=== Metrik ({mode}) ===")
    print(f"dokumen         : {len(inventory.units)} unit, {len(inventory.targets())} target CLASSIFY, {len(inventory.src.sections)} section")
    print(f"cakupan laporan : {len(entries)} unit"
          + (f" (unit di luar cakupan tidak dihitung: {outside})" if scope is not None else " (seluruh dokumen)")
          + f"; bermakna {counts['meaningful']}, struktural {counts['by_state']['STRUCTURAL']}")
    print("ledger final    : " + ("YA, setelah finalisasi dan temuan omission (seperti run() di compile nyata)" if finalized
                                  else "BELUM, tahap berhenti sebelum OMISSION; state apa adanya"))
    print(f"call fisik      : {len(usage['calls'])}   token masuk {usage['totals']['input_tokens']}, keluar {usage['totals']['output_tokens']}   "
          f"waktu {seconds:.1f} dtk")
    for stage, row in usage["by_stage"].items():
        seconds_of = [c["seconds"] for c in usage["calls"] if (c.get("stage") or c["role"]) == stage]
        print(f"  {stage:<9}: {row['calls']:>3} call, masuk {row['input_tokens']:>6}, keluar {row['output_tokens']:>6}, "
              f"{row['seconds']:.1f} dtk (p50 {percentile(seconds_of, 0.5):.1f}, p95 {percentile(seconds_of, 0.95):.1f} dtk/call)")
    print(f"request fisik   : {pipeline.requests} (transien dicoba ulang: {sum(1 for c in usage['calls'] if c.get('note') == 'transient')})")
    print("model per role  : " + ", ".join(f"{role}={pipeline.config.chain(role)[0]}" for role in ("CLASSIFY", "EXTRACT", "ENRICH", "OMISSION")))
    classify, extract, enrich = stages["classify"], stages["extract"], stages["enrich"]
    labels = {}
    for entry in entries.values():
        if entry.label:
            labels[entry.label] = labels.get(entry.label, 0) + 1
    print(f"klasifikasi     : {labels or '-'}; tidak dijawab {len(classify.failed)}")
    rules = 0
    if extract is not None:
        rules = len(extract.rules)
        print(f"rule            : diterima {rules}, ditolak {extract.rejected_rules}, anchor ditolak {extract.anchors_rejected}, "
              f"unit gagal setelah retry {len(extract.failed)}")
        codes = {}
        for item in extract.rejected_log:
            codes[item["code"]] = codes.get(item["code"], 0) + 1
        if codes:
            print(f"  penolakan     : {codes}")
        print("  anchor ditolak: " + ", ".join(f"{c}={codes.get(c, 0)}" for c in ("ANCHOR_NOT_FOUND", "ANCHOR_AMBIGUOUS", "ANCHOR_WRONG_UNIT",
                                                                                 "ANCHOR_TOO_SHORT", "ANCHOR_TOO_LONG")))
        if pipeline.stopped_signatures:
            print(f"  berhenti karena signature berulang: {[(s['code'], s['ref'], s['model']) for s in pipeline.stopped_signatures[:10]]}")
        print(f"  dibanding baseline v1 ({args.baseline_rules} rule untuk batch 1): {rules - args.baseline_rules:+d} "
              f"(hanya perbandingan jumlah, bukan kualitas; butuh gold SME)")
    if enrich is not None:
        extra = usage["by_stage"].get("ENRICH", {}).get("calls", 0)
        if rules:
            metrics = pipeline.usage_summary()["by_stage"].get("ENRICH", {})
            invalid = dict(sorted(enrich.invalid_by_code.items()))
            print(f"ENRICH          : {len(enrich.accepted)} rule diperkaya, gagal {len(stages['enrich_failed'])}, "
                  f"{extra} call ({extra / rules:.2f} per rule), batch efektif {metrics.get('effective_batch_size', 0)} "
                  f"(ukuran {dict(sorted(enrich.batch_sizes.items()))}), invalid {invalid or '-'}, "
                  f"missing {len(enrich.missing_rules)}, retry item {enrich.retry_items}, split {enrich.splits}")
        else:
            print("ENRICH          : tidak ada rule")
    omission = stages["omission"]
    if omission is not None:
        codes = {}
        for item in omission.unsupported:
            codes[item["code"]] = codes.get(item["code"], 0) + 1
        print(f"OMISSION        : {len(omission.findings)} temuan berdasar valid, unit diperiksa {len(omission.checked)}, "
              f"item ditolak {len(omission.rejected)}")
        print(f"  temuan tanpa dasar yang dibuang: {len(omission.unsupported)} {codes or ''} "
              f"pada unit {sorted({i['unit'] for i in omission.unsupported if i['unit']})[:12] or '-'}")
    print(f"ledger (cakupan): {counts['by_state']}")
    print(f"hitungan        : inventory {counts['inventory']}, classified {counts['classified']}, linked {counts['linked']}, "
          f"unresolved {counts['unresolved']}; unit ber-kata-kewajiban yang bukan REQUIREMENT/MIXED: {counts['cue_not_requirement']}")
    print(f"batch dipecah   : {sum(1 for n in pipeline.notes if n['code'] == 'BATCH_SPLIT')}, circuit breaker {pipeline.breaker_trips}"
          + (f", ANGGARAN HABIS: {pipeline.budget_hit}" if pipeline.budget_hit else ""))
    for note in pipeline.notes[:8]:
        print(f"  catatan: {note['code']} {note.get('batch', '')} {note.get('message', '')[:120]}")
    if args.estimate_sections:
        est = estimate_calls(inventory, ledger, rules, pipeline.settings, args.estimate_sections)
        total = sum(est[k] for k in ("CLASSIFY", "EXTRACT", "ENRICH", "OMISSION"))
        print(f"\nperkiraan untuk {args.estimate_sections} section (skala {est['scale']}x dari {est['sections_basis']} section di sini, "
              f"~{est['units_meaningful']} unit bermakna): CLASSIFY {est['CLASSIFY']}, EXTRACT {est['EXTRACT']}, "
              f"ENRICH {est['ENRICH']}, OMISSION {est['OMISSION']}, total ~{total} call (belum termasuk retry/pemecahan batch)")


def run_v2(args):
    from app.policy.bedrock.config import BedrockConfig, BedrockConfigError, load_v2_settings
    from app.policy.bedrock.extractors import ExtractorError
    from app.policy.shared.splitter import split_markdown
    from app.policy.shared.units import build_inventory
    from app.policy.v2.runner import V2Pipeline

    markdown, source = load_markdown(args)
    src = split_markdown(markdown)
    if args.live:
        from app.envfile import load_env

        load_env()
        from app.policy.bedrock.config import load_config
        from app.policy.bedrock.extractor import make_client

        try:
            config, settings = load_config(), load_v2_settings()
        except BedrockConfigError as error:
            sys.exit(str(error))
        if args.model:
            config = BedrockConfig(config.region, (args.model,), {})
        client = RecordingClient(make_client(config, v2=True), OUT)
        mode = "LIVE Bedrock"
        print("PERINGATAN: mode --live mengirim isi dokumen ke Amazon Bedrock dan menimbulkan biaya.")
        print(f"jawaban mentah disimpan di {OUT} (berisi teks policy, jangan dibagikan)\n")
    else:
        from app.policy.v2.offline import OfflineV2Client

        config = BedrockConfig(region="offline", pool=("offline-fixture",))
        settings, client, mode = load_v2_settings({}), OfflineV2Client(), "OFFLINE, model tiruan"
    if args.no_retry:
        config = BedrockConfig(config.region, config.pool[:1], {})
        settings = replace(settings, max_feedback_retries=0, max_transient_attempts=1, split_batches=False)
    if args.max_tokens:
        settings = replace(settings, max_output_tokens=args.max_tokens)

    inventory = build_inventory(src)
    restrict = None
    if args.units:
        restrict = parse_units_spec(inventory, args.units)
    if args.through:
        wanted = sections_of_old_batches(src, args.through)
        through = {u.unit_key for u in inventory.units if u.section_id in wanted}
        restrict = through if restrict is None else restrict & through
    limit = "" if restrict is None else f"   (dibatasi ke {len(restrict)} unit)"
    print(f"mode            : {mode}\nsumber          : {source}\ntahap           : {args.stage}{limit}\n"
          f"model           : {', '.join(config.chain('CLASSIFY'))}\n"
          f"pengaturan      : {settings.classify_units}/{settings.extract_units}/{settings.omission_units} unit per batch "
          f"(classify/extract/omission), anggaran input {settings.input_budget_tokens} token, output maks {settings.max_output_tokens}, "
          f"retry umpan-balik {settings.max_feedback_retries}")
    pipeline = V2Pipeline(config, client, settings)
    started = time.time()
    try:
        stages = pipeline.execute(src, args.stage, restrict)
    except ExtractorError as error:
        print(f"\nGAGAL: {error}")
        return 1
    view = final_view(pipeline, stages, restrict)
    print_report(args, pipeline, stages, time.time() - started, mode, restrict, view)
    print_details(args, pipeline, stages, view, restrict)
    if pipeline.budget_hit:
        path = write_checkpoint(args, pipeline, stages, mode)
        print(f"\nTIDAK LENGKAP: budget/deadline tercapai ({pipeline.budget_hit}). Ini hasil diagnostik, bukan hasil kompilasi.")
        print(f"checkpoint ditulis ke {path.relative_to(BACKEND)} (berisi teks policy; folder git-ignored; tidak dicetak)")
        return 3
    return 0


def run_v1(args):
    """The old EXTRACT diagnosis: one call per v1 batch, live only."""
    if not args.live:
        sys.exit("--pipeline v1 hanya berjalan dengan --live (memanggil Bedrock). Gunakan --pipeline v2 untuk replay offline.")
    from app.envfile import load_env

    load_env()
    from app.policy.shared.assemble import normalize_output
    from app.policy.bedrock.config import BedrockConfigError, load_config
    from app.policy.bedrock.extractor import BedrockCallError, BedrockExtractor, make_batches, make_client
    from app.policy.shared.contract import CompileOutput
    from app.policy.bedrock.extractors import HeuristicExtractor
    from app.policy.legacy.prompts import extract_prompt, extract_system
    from app.policy.shared.splitter import split_markdown

    try:
        config = load_config()
    except BedrockConfigError as error:
        sys.exit(str(error))
    model = args.model or config.chain("EXTRACT")[0]
    client = make_client(config)
    if args.max_tokens:
        client.max_tokens = args.max_tokens
    extractor = BedrockExtractor(config, client)
    markdown, _ = load_markdown(args)
    src = split_markdown(markdown)
    document_map = HeuristicExtractor().map(src)
    batches = make_batches(src, extractor.batch_chars, args.batch_sections or extractor.batch_sections)
    schema, system = extractor._schema(CompileOutput), extract_system()
    OUT.mkdir(exist_ok=True)
    print(f"model       : {model}\nbatch       : {len(batches)} (diperiksa 1..{min(args.through or 1, len(batches))})\n")
    earlier = []
    for number, batch in enumerate(batches[: args.through or 1], 1):
        started = time.time()
        try:
            reply = client.converse(model, system, [{"role": "user", "text": extract_prompt(src, batch, document_map, earlier)}],
                                    schema, "CompileOutput", "CompileOutput for the policy compiler")
        except BedrockCallError as error:
            print(f"[batch {number}] GAGAL memanggil model: {error.code}: {error.message}")
            return 1
        raw = OUT / f"batch{number}_{model.replace(':', '_').replace('/', '_')}.json"
        raw.write_text(reply["text"], encoding="utf-8")
        print(f"[batch {number}] {time.time() - started:.0f} dtk, token masuk {reply['input_tokens']}, keluar {reply['output_tokens']}, "
              f"stop={reply['stop_reason']}")
        parsed, problems = extractor._parse(CompileOutput, reply["text"], {"external_keys": {item[0] for item in earlier}})
        if parsed is not None:
            problems += extractor.batch_check(src, set(batch))(parsed)
        if problems:
            print(f"  DITOLAK, {len(problems)} masalah (jawaban mentah: {raw.name}):")
            for problem in problems[:25]:
                print("   -", problem[:220])
            return 2
        rules = [rule for section in parsed.sections for rule in section.rules]
        _, notes = normalize_output(parsed, src.text)
        print(f"  LOLOS: {len(rules)} rule; catatan normalisasi {len(notes)}")
        earlier.extend((rule.local_key, section.section_id, rule.requirement, rule.source.quote)
                       for section in parsed.sections for rule in section.rules)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pipeline", choices=("v1", "v2"), default="v2")
    parser.add_argument("--stage", choices=("classify", "extract", "enrich", "all"), default="all",
                        help="berhenti setelah tahap ini (tahap sebelumnya tetap dijalankan karena masukannya)")
    parser.add_argument("--file", help="Markdown yang diputar ulang (default: fixture sintetis)")
    parser.add_argument("--version-id", type=int, help="ambil source_markdown dari DB (membaca backend/.env untuk koneksi)")
    parser.add_argument("--units", help="batasi ke unit: sec-2..sec-13, sec-4,sec-7 atau U000010..U000050")
    parser.add_argument("--through", type=int, help="batasi ke section dari batch lama 1..N (batching v1, mis. 2 = sec-2..13)")
    parser.add_argument("--live", action="store_true", help="PANGGIL Amazon Bedrock sungguhan (biaya, kirim teks policy)")
    parser.add_argument("--offline", action="store_true", help="eksplisit offline (default)")
    parser.add_argument("--no-retry", action="store_true", help="satu percobaan per batch, model pertama saja, tanpa pemecahan batch")
    parser.add_argument("--model", help="paksa satu model (mode live)")
    parser.add_argument("--max-tokens", type=int, help="batas token keluaran per call")
    parser.add_argument("--batch-sections", type=int, help="(v1) section per batch")
    parser.add_argument("--list-rules", action="store_true", help="cetak rule: kunci, unit, obligation, evaluasi, requirement ringkas (maks 100 karakter)")
    parser.add_argument("--list-gaps", action="store_true", help="cetak unit ber-kata-kewajiban yang bukan rule (kunci dan metadata saja)")
    parser.add_argument("--probe", help="kata kunci dipisah koma: cetak kunci unit/rule yang cocok, bukan teksnya")
    parser.add_argument("--baseline-rules", type=int, default=8, help="jumlah rule baseline v1 untuk batch 1 (default 8)")
    parser.add_argument("--estimate-sections", type=int, default=44, help="cetak perkiraan call untuk dokumen sebesar N section (0 = tidak)")
    args = parser.parse_args()
    if args.live and args.offline:
        sys.exit("--live dan --offline tidak bisa bersamaan")
    return run_v1(args) if args.pipeline == "v1" else run_v2(args)


if __name__ == "__main__":
    sys.exit(main())
