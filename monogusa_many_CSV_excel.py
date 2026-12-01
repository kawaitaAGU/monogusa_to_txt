"""Combine Monoxer CSVs into an Excel/Numbers-ready tab-separated TXT.

Web: streamlit run monogusa_many_CSV_excel.py
Mac: python3 monogusa_many_CSV_excel.py --desktop CSV_FILE [CSV_FILE ...]
"""

import argparse
import base64
import csv
from dataclasses import dataclass
from datetime import date
import io
import json
from pathlib import Path
import re
import statistics
import unicodedata
import uuid


@dataclass(frozen=True)
class StudentResult:
    name: str
    score: int | None


@dataclass
class Exam:
    filename: str
    day: str
    year: int | None
    subject: str
    number: str
    kind: str
    week: str
    count: int
    students: dict[int, StudentResult]
    skipped: int

    @property
    def key(self):
        return self.year, self.day, self.subject, self.number, self.kind


def decode_csv(data):
    encodings = ("utf-16",) if data.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "cp932")
    for encoding in encodings:
        try:
            return data.decode(encoding)
        except UnicodeError:
            pass
    raise ValueError("文字コードを読み取れません。UTF-8で保存したCSVを使用してください。")


def parse_filename(filename):
    title = unicodedata.normalize("NFKC", Path(filename).stem).strip()
    title = re.sub(r"_scores$", "", title, flags=re.I)
    title = re.sub(r"\d+問$", "", title)
    week_match = re.match(r"第(\d+)週[_\s]*", title)
    week = week_match.group(1) if week_match else ""
    if week_match:
        title = title[week_match.end():]
    match = re.match(r"^(?:(20\d{2})[-_]?)?(\d{2})(\d{2})[_\s]*(.+)$", title)
    if not match:
        raise ValueError("ファイル名の先頭に日付が必要です（例：第34週_1123口外⑳プレテスト.csv）。")
    year, month, day, rest = match.groups()
    year = int(year) if year else None
    try:
        date(year or 2000, int(month), int(day))
    except ValueError as exc:
        raise ValueError("ファイル名の日付が正しくありません。") from exc
    label_day = month + day
    rest = rest.strip(" _")
    if re.fullmatch(r"(?:WT|Weekly(?:\s*Test)?|ウィークリー(?:テスト)?|週間テスト)", rest, re.I):
        subject, number, kind = "", "", "Weekly"
    else:
        check = re.fullmatch(r"(?:理解度)?確認(?:テスト)?[_\s]*(.+)", rest)
        check_suffix = re.fullmatch(r"(.+?)[_\s]*(?:理解度)?確認(?:テスト)?", rest)
        if check or check_suffix:
            subject = (check or check_suffix).group(1).strip(" _")
            number, kind = "確認", "確認"
        else:
            test = re.fullmatch(r"(.+?)[_\s]*(プレテスト|ポストテスト|Pre|Pst|Post)", rest, re.I)
            if not test:
                raise ValueError("ファイル名からPre・Pst・WT・確認テストの種類を読み取れません。")
            prefix, kind_text = test.groups()
            kind = "Pre" if kind_text.lower() in {"pre", "プレテスト"} else "Pst"
            serial = re.fullmatch(r"(.+?)[_\s]*(?:第)?(\d+)(?:回)?", prefix)
            if serial:
                subject, n = serial.groups()
                number = f"第{int(n):02d}"
            else:
                subject, number = prefix, ""
            subject = subject.strip(" _")
    subject = {"口腔外科": "口外", "放射線": "放射", "生化学": "生化",
               "冠橋義歯": "冠橋", "衛生学": "衛生", "小児歯科": "小児"}.get(subject, subject)
    return label_day, year, subject, number, kind, week


def integer(value, row_number, column):
    if not re.fullmatch(r"[0-9]+", value):
        raise ValueError(f"{row_number}行目：{column}が空欄、または整数ではありません。")
    return int(value)


def parse_csv(filename, data):
    metadata = parse_filename(filename)
    try:
        reader = csv.reader(io.StringIO(decode_csv(data)), strict=True)
        rows = [(n, row) for n, row in enumerate(reader, 1) if any(v.strip() for v in row)]
    except csv.Error as exc:
        raise ValueError("CSVの区切りや引用符が不正です。") from exc
    if not rows:
        raise ValueError("CSVが空です。")
    header = [unicodedata.normalize("NFKC", h).strip() for h in rows[0][1]]
    required = {"生徒番号", "表示名", "正解数", "回答状態"}
    if not required.issubset(header) or len(header) != len(set(header)):
        raise ValueError("回答者別CSVの生徒番号・表示名・正解数・回答状態が必要です。列名の重複も確認してください。")
    questions = [int(m.group(1)) for h in header if (m := re.fullmatch(r"問題\((\d+)\)", h))]
    count = len(questions)
    if not count or sorted(questions) != list(range(1, count + 1)):
        raise ValueError("問題(1)、問題(2)…の列から問題数を読み取れません。")
    students, skipped = {}, 0
    status_index = header.index("回答状態")
    for row_number, values in rows[1:]:
        if (status_index < len(values) < len(header) and values[status_index].strip() == "未回答"
                and all(re.fullmatch(r"問題\(\d+\)", h) for h in header[len(values):])):
            values += [""] * (len(header) - len(values))
        if len(values) != len(header):
            raise ValueError(f"{row_number}行目：列数が見出しと一致しません。")
        row = dict(zip(header, (v.strip() for v in values)))
        if not row["生徒番号"] or not row["表示名"]:
            raise ValueError(f"{row_number}行目：生徒番号または表示名が空欄です。")
        if not re.fullmatch(r"[0-9]+", row["生徒番号"]):
            skipped += 1
            continue
        student_id = int(row["生徒番号"])
        if student_id in students:
            raise ValueError(f"{row_number}行目：生徒番号が重複しています。")
        status = row["回答状態"]
        if status not in {"回答済み", "完了", "未回答", "回答中"}:
            raise ValueError(f"{row_number}行目：対応していない回答状態です。")
        # Only completed attempts contribute scores or summary statistics.
        score = None
        if status in {"回答済み", "完了"}:
            score = integer(row["正解数"], row_number, "正解数")
            if score > count:
                raise ValueError(f"{row_number}行目：正解数が問題数を超えています。")
            if {"不正解数", "未回答数"}.issubset(header):
                total = score + integer(row["不正解数"], row_number, "不正解数") + integer(row["未回答数"], row_number, "未回答数")
                if total != count:
                    raise ValueError(f"{row_number}行目：正解・不正解・未回答の合計が問題数と一致しません。")
        name = re.sub(r"\s+", " ", unicodedata.normalize("NFC", row["表示名"]))
        students[student_id] = StudentResult(name, score)
    if not students:
        raise ValueError("数字の生徒番号を持つ学生が見つかりません。")
    return Exam(filename, *metadata, count, students, skipped)


def make_slots(exams, chronological=True):
    # Reserve both Pre/Pst columns even when only one CSV was uploaded.
    slots = {}
    for exam in exams:
        if exam.key in slots and slots[exam.key] is not None:
            raise ValueError(f"同じテストが複数あります：{exam.filename}。1つだけ選んでください。")
        slots[exam.key] = exam
        if exam.kind in {"Pre", "Pst"}:
            other = "Pst" if exam.kind == "Pre" else "Pre"
            slots.setdefault((*exam.key[:-1], other), None)

    def sort_key(key):
        year, day, subject, number, kind = key
        group = {"Pre": 0, "Pst": 0, "Weekly": 1, "確認": 2}[kind]
        day_key = (year or 2000, int(day))
        rest = (subject, number, {"Pre": 0, "Pst": 1, "Weekly": 2, "確認": 3}[kind])
        return (*day_key, group, *rest) if chronological else (group, *day_key, *rest)

    years = {exam.year for exam in exams}
    if None in years and len(years) > 1:
        raise ValueError("年付きと年なしの日付が混在しています。ファイル名の日付形式を揃えてください。")
    return [(key, slots[key]) for key in sorted(slots, key=sort_key)]


def spreadsheet_text(value):
    # Prevent names from being interpreted as formulas when pasted into a sheet.
    return "'" + value if value.startswith(("=", "+", "-", "@")) else value


def build_table(files, chronological=True):
    if not files:
        raise ValueError("CSVファイルを選んでください。")
    exams = []
    for filename, data in files:
        try:
            exams.append(parse_csv(filename, data))
        except ValueError as exc:
            raise ValueError(f"{filename}：{exc}") from exc
    slots = make_slots(exams, chronological)
    names = {}
    for exam in exams:
        for student_id, result in exam.students.items():
            previous = names.get(student_id)
            if previous and re.sub(r"\s", "", previous) != re.sub(r"\s", "", result.name):
                raise ValueError("同じ生徒番号に異なる氏名があります。CSVの表示名を確認してください。")
            if previous is None or (" " in result.name and " " not in previous):
                names[student_id] = result.name

    rows = [[""] for _ in range(4)]
    previous_group = None
    for key, exam in slots:
        year, day, subject, number, kind = key
        group = key[:-1]
        repeated = kind == "Pst" and previous_group == group
        date_label = f"{year}{day}" if year else day
        for row, value in zip(rows, ["" if repeated else date_label,
                                     "" if repeated else subject,
                                     "" if repeated else number,
                                     "" if kind == "確認" else kind]):
            row.extend([value, ""])
        previous_group = group
    for student_id in sorted(names):
        row = [spreadsheet_text(names[student_id])]
        for _, exam in slots:
            result = exam.students.get(student_id) if exam else None
            row.extend([result.score, exam.count] if result is not None and result.score is not None else ["", ""])
        rows.append(row)
    means, deviations = ["平均"], ["標準偏差"]
    for _, exam in slots:
        scores = [r.score for r in exam.students.values() if r.score is not None] if exam else []
        means.extend([f"{statistics.mean(scores):.2f}", exam.count] if scores else ["", ""])
        deviations.extend([f"{statistics.pstdev(scores):.2f}", ""] if scores else ["", ""])
    rows.extend([means, deviations])
    text = io.StringIO(newline="")
    csv.writer(text, delimiter="\t", lineterminator="\n").writerows(rows)
    weeks = {e.week for e in exams}
    prefix = f"第{next(iter(weeks))}週_" if len(weeks) == 1 and "" not in weeks else ""
    days = sorted((f"{e.year}{e.day}" if e.year else e.day) for e in exams)
    filename = f"{prefix}成績一覧_{days[0]}-{days[-1]}.txt"
    return {"filename": filename, "data": text.getvalue().encode("utf-8-sig"),
            "students": len(names), "exams": len(exams), "skipped": sum(e.skipped for e in exams)}


def download_html(output):
    payload = json.dumps({"name": output["filename"], "data": base64.b64encode(output["data"]).decode("ascii"),
                          "id": uuid.uuid4().hex}, ensure_ascii=True).replace("<", "\\u003c")
    return """<!doctype html><html><body><script>
const file = PAYLOAD;
let done = false;
try {
  done = sessionStorage.getItem('batch-export') === file.id;
  sessionStorage.setItem('batch-export', file.id);
} catch (_) {}
if (!done) {
  const bytes = Uint8Array.from(atob(file.data), c => c.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], {type:'text/plain;charset=utf-8'}));
  const link = document.createElement('a');
  link.href = url; link.download = file.name; document.body.appendChild(link);
  link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 60000);
}
</script></body></html>""".replace("PAYLOAD", payload)


def main():
    import streamlit as st
    import streamlit.components.v1 as components

    st.set_page_config(page_title="まとめて成績一覧", layout="centered")
    st.title("まとめて成績一覧")
    st.caption("CSVをまとめて入れて「確認」を押すと、全種類を日付順に並べたTXTを作成します。Excel・Numbersに貼り付けられます。")
    with st.form("batch_export"):
        files = st.file_uploader("CSVファイルをまとめてドラッグ＆ドロップしてください", type=["csv"], accept_multiple_files=True)
        submitted = st.form_submit_button("確認", type="primary")
    if submitted:
        st.session_state.pop("batch_output", None)
        try:
            output = build_table([(f.name, f.getvalue()) for f in files], chronological=True)
            st.session_state["batch_output"] = output
            html = download_html(output)
            if hasattr(st, "iframe"):
                st.iframe(html, height=1)
            else:
                components.html(html, height=1)
        except ValueError as exc:
            st.error(str(exc))
    st.caption("未回答・回答中・データなしは空欄です。平均・標準偏差は回答済みの正解数で計算します。")
    st.caption("Desktopに保存する場合は、ブラウザのダウンロード先をDesktopに設定してください。")
    output = st.session_state.get("batch_output")
    if output:
        st.success(f"{output['students']}名・{output['exams']}テストの一覧を作成しました。")
        if output["skipped"]:
            st.caption(f"数字以外の生徒番号を持つ行を延べ{output['skipped']}件除外しました。")
        st.download_button("TXTを保存", data=output["data"], file_name=output["filename"], mime="text/plain")


def save_to_desktop(paths, chronological=True):
    output = build_table([(p.name, p.read_bytes()) for p in paths], chronological)
    target = Path.home() / "Desktop" / output["filename"]
    candidate = target
    suffix = 1
    while candidate.exists():
        candidate = target.with_name(f"{target.stem}_{suffix}{target.suffix}")
        suffix += 1
    candidate.write_bytes(output["data"])
    return candidate


if __name__ == "__main__":
    import sys
    if "--desktop" in sys.argv:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--desktop", nargs="+", type=Path, required=True, metavar="CSV")
        parser.add_argument("--grouped", action="store_true", help="種類ごとの日付順にする場合のみ指定")
        args = parser.parse_args()
        try:
            print(save_to_desktop(args.desktop, not args.grouped))
        except (ValueError, OSError) as exc:
            parser.exit(1, f"エラー：{exc}\n")
    else:
        main()
