"""Compare SME labels with what the compiler produced for the sampled units. Read-only and offline.

  python -m app.cli.compare_sme [--csv ../data/diagnose/sme_labels_template.csv] [--context ../data/diagnose/sme_context_v2.json] [--report report.json]

Inputs: the CSV the SME filled (data/diagnose/sme_labels_template.csv) and the context file written with the sample
(data/diagnose/sme_context_v2.json: per unit the model label, whether a rule and an omission finding exist). Nothing is called,
nothing is written, no SOP text is printed. If no SME label is filled in, it says so and prints no number.

The numbers describe THIS SAMPLE only. The sample is not random over the document, so they are not rates of the compiler.
"""
import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
OUT = BACKEND.parent / "data" / "diagnose"
LABELS = {"OBLIGATION", "NOT_OBLIGATION", "PURPOSE", "SCOPE", "CONTEXT"}
YES_NO = {"YA", "TIDAK", "NA", ""}
PREDICTED_OBLIGATION = {"REQUIREMENT", "MIXED"}
COLUMNS = ["unit_key", "kelompok", "label_sme", "rule_benar", "atomic_ok", "requirement_mandiri", "omission_benar",
           "kewajiban_terlewat", "catatan"]


def read_rows(path):
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return [{key: (value or "").strip() for key, value in row.items()} for row in csv.DictReader(handle)]


def problems_in(rows, units):
    problems = []
    seen = set()
    for number, row in enumerate(rows, 2):
        key = row.get("unit_key", "")
        if key not in units:
            problems.append(f"baris {number}: unit_key {key!r} tidak ada di file konteks")
        if key in seen:
            problems.append(f"baris {number}: unit_key {key} dobel")
        seen.add(key)
        label = row.get("label_sme", "").upper()
        if label and label not in LABELS:
            problems.append(f"baris {number}: label_sme {label!r} tidak dikenal")
        for column in ("rule_benar", "atomic_ok", "requirement_mandiri", "omission_benar", "kewajiban_terlewat"):
            if row.get(column, "").upper() not in YES_NO:
                problems.append(f"baris {number}: {column} = {row[column]!r}, harus YA/TIDAK/NA")
    return problems


def ratio(yes, total):
    return {"ya": yes, "dari": total, "nilai": round(yes / total, 3) if total else None}


def count_yes_no(rows, column):
    answered = [r[column].upper() for r in rows if r.get(column, "").upper() in ("YA", "TIDAK")]
    return ratio(answered.count("YA"), len(answered))


def compute(rows, units):
    """Metrics over the labelled rows. Returns None when there is no SME label at all."""
    labelled = [r for r in rows if r.get("label_sme", "").upper() in LABELS]
    if not labelled:
        return None
    info = lambda r: units[r["unit_key"]]
    label = lambda r: r["label_sme"].upper()
    predicted = lambda r: info(r)["model_label"] in PREDICTED_OBLIGATION
    actual = lambda r: label(r) == "OBLIGATION"
    with_rule = [r for r in labelled if info(r)["has_rule"]]
    with_finding = [r for r in labelled if info(r)["has_finding"]]
    obligation_without_rule = [r for r in labelled if actual(r) and not info(r)["has_rule"]]
    missed = [r for r in obligation_without_rule if not info(r)["has_finding"]]
    caught = [r for r in obligation_without_rule if info(r)["has_finding"]]
    confusion = Counter((info(r)["model_label"], label(r)) for r in labelled)
    false_positive = [r for r in labelled if predicted(r) and not actual(r)]
    false_negative = [r for r in labelled if not predicted(r) and actual(r)]
    return {
        "unit_berlabel": len(labelled), "unit_total": len(rows),
        "distribusi_label_sme": dict(Counter(label(r) for r in labelled)),
        "omission_precision": count_yes_no(with_finding, "omission_benar"),
        "omission_recall_sampel": ratio(len(caught), len(obligation_without_rule)),
        "kewajiban_nyata_terlewat": {"unit": sorted(r["unit_key"] for r in missed), "jumlah": len(missed),
                                     "dari_unit_obligation_tanpa_rule": len(obligation_without_rule)},
        "ditandai_sme_terlewat": sum(1 for r in labelled if r.get("kewajiban_terlewat", "").upper() == "YA"),
        "klasifikasi": {
            "false_positive": {"jumlah": len(false_positive), "per_label_sme": dict(Counter(label(r) for r in false_positive)),
                               "unit": sorted(r["unit_key"] for r in false_positive)},
            "false_negative": {"jumlah": len(false_negative), "per_label_model": dict(Counter(info(r)["model_label"] for r in false_negative)),
                               "unit": sorted(r["unit_key"] for r in false_negative)},
            "matriks_label_model_vs_sme": {f"{m} -> {s}": n for (m, s), n in sorted(confusion.items(), key=str)}},
        "rule_precision": count_yes_no(with_rule, "rule_benar"),
        "atomicity": count_yes_no(with_rule, "atomic_ok"),
        "requirement_mandiri": count_yes_no(with_rule, "requirement_mandiri"),
        "per_kelompok": {g: sum(1 for r in labelled if r["kelompok"] == g) for g in sorted({r["kelompok"] for r in labelled})},
    }


def load_unsupported(context, report_path):
    if report_path:
        data = json.loads(Path(report_path).read_text(encoding="utf-8"))
        data = data.get("v2", data)
        return data.get("metrics", {}).get("omission_unsupported_findings"), f"laporan {Path(report_path).name}"
    return context.get("omission_unsupported_findings_new_rules"), "file konteks (rekaman lama)"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--csv", default=str(OUT / "sme_labels_template.csv"))
    parser.add_argument("--context", default=str(OUT / "sme_context_v2.json"))
    parser.add_argument("--report", help="JSON validation_report (atau bagian v2) untuk jumlah temuan omission tanpa dasar")
    args = parser.parse_args(argv)
    context = json.loads(Path(args.context).read_text(encoding="utf-8"))
    units = context["units"]
    rows = read_rows(args.csv)
    problems = problems_in(rows, units)
    if problems:
        print("MASALAH PADA CSV (perbaiki sebelum dibandingkan):")
        for problem in problems[:30]:
            print("  -", problem)
        return 2
    result = compute(rows, units)
    if result is None:
        print("BELUM ADA LABEL SME: tidak ada klaim. (kolom label_sme kosong di semua baris)")
        return 0
    unsupported, source = load_unsupported(context, args.report)
    print(f"unit berlabel SME: {result['unit_berlabel']} dari {result['unit_total']}; per kelompok {result['per_kelompok']}")
    print(f"distribusi label SME: {result['distribusi_label_sme']}")
    for name in ("omission_precision", "omission_recall_sampel", "rule_precision", "atomicity", "requirement_mandiri"):
        value = result[name]
        print(f"{name}: {value['ya']}/{value['dari']}" + (f" = {value['nilai']}" if value['nilai'] is not None else " (tidak ada penyebut)"))
    missed = result["kewajiban_nyata_terlewat"]
    print(f"kewajiban nyata terlewat (OBLIGATION tanpa rule dan tanpa temuan): {missed['jumlah']} dari {missed['dari_unit_obligation_tanpa_rule']} "
          f"unit OBLIGATION tanpa rule; unit {missed['unit']}")
    fp, fn = result["klasifikasi"]["false_positive"], result["klasifikasi"]["false_negative"]
    print(f"klasifikasi: false positive {fp['jumlah']} (per label SME {fp['per_label_sme']}), false negative {fn['jumlah']} "
          f"(per label model {fn['per_label_model']})")
    print(f"matriks label model -> label SME: {result['klasifikasi']['matriks_label_model_vs_sme']}")
    print(f"temuan omission dibuang karena tanpa dasar: {unsupported} (sumber: {source})")
    print("Catatan: sampel tidak acak atas seluruh dokumen dan kecil; angka ini bukan akurasi compiler.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
