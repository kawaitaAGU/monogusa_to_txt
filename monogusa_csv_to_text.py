"""Monoxer CSV upload frontend. Run: streamlit run monogusa_csv_to_text.py"""

import csv
import io
from pathlib import Path
import re
import unicodedata
import uuid

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from monogusa_to_text import (
    make_download_html,
    make_graph,
    make_output_text,
    mask_name,
    safe_filename,
)


def decode_csv(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ("utf-16",)
    else:
        encodings = ("utf-8-sig", "cp932")
    for encoding in encodings:
        try:
            return data.decode(encoding)
        except UnicodeError:
            continue
    raise ValueError("CSVの文字コードを読み取れません。UTF-8で保存したCSVを使用してください。")


def read_count(value, row_number, column):
    if not re.fullmatch(r"[0-9]+", value):
        raise ValueError(f"CSVの{row_number}行目：{column}が空欄、または整数ではありません。")
    return int(value)


def parse_export_csv(data):
    """Return masked results and question count; never log or persist raw CSV."""
    try:
        rows = list(csv.reader(io.StringIO(decode_csv(data)), strict=True))
    except csv.Error as exc:
        raise ValueError("CSVの区切りや引用符が不正です。元のCSVをもう一度出力してください。") from exc
    rows = [(i, row) for i, row in enumerate(rows, start=1) if any(c.strip() for c in row)]
    if not rows:
        raise ValueError("CSVが空です。")

    header = [unicodedata.normalize("NFC", c).strip() for c in rows[0][1]]
    required = {"生徒番号", "表示名", "正解数", "回答状態"}
    if not required.issubset(header):
        raise ValueError("モノグサの回答者別CSVを選んでください。生徒番号・表示名・正解数・回答状態が必要です。")
    if len(header) != len(set(header)):
        raise ValueError("CSVの列名が重複しています。元のCSVを使用してください。")

    question_numbers = []
    for column in header:
        match = re.fullmatch(r"問題\(([0-9]+)\)", unicodedata.normalize("NFKC", column))
        if match:
            question_numbers.append(int(match.group(1)))
    question_count = len(question_numbers)
    if question_count == 0 or sorted(question_numbers) != list(range(1, question_count + 1)):
        raise ValueError("問題(1)、問題(2)…の列から問題数を読み取れません。問題列を含むCSVを使用してください。")

    statuses = {"回答済み", "回答中", "未回答", "完了"}
    results = []
    skipped = 0
    seen_ids = set()
    for row_number, values in rows[1:]:
        # Monoxer omits trailing problem cells entirely for unanswered rows.
        status_index = header.index("回答状態")
        if (status_index < len(values) < len(header)
                and values[status_index].strip() == "未回答"
                and all(re.fullmatch(r"問題\([0-9]+\)", unicodedata.normalize("NFKC", c))
                        for c in header[len(values):])):
            values += [""] * (len(header) - len(values))
        if len(values) != len(header):
            raise ValueError(f"CSVの{row_number}行目：列数が見出しと一致しません。")
        row = dict(zip(header, (v.strip() for v in values)))
        student_id = row["生徒番号"]
        if not student_id or not row["表示名"]:
            raise ValueError(f"CSVの{row_number}行目：生徒番号または表示名を確認してください。")
        # Match the original app's numeric student IDs, excluding test accounts.
        if not re.fullmatch(r"[0-9]+", student_id):
            skipped += 1
            continue
        # Compare numeric IDs without losing the original leading zeros in the input.
        order = int(student_id)
        if order in seen_ids:
            raise ValueError(f"CSVの{row_number}行目：生徒番号が重複しています。")
        seen_ids.add(order)
        if row["回答状態"] not in statuses:
            raise ValueError(f"CSVの{row_number}行目：対応していない回答状態です。")
        unanswered = row["回答状態"] == "未回答"
        score = 0 if unanswered else read_count(row["正解数"], row_number, "正解数")
        if score > question_count:
            raise ValueError(f"CSVの{row_number}行目：正解数が問題数を超えています。")
        if not unanswered and {"不正解数", "未回答数"}.issubset(header):
            wrong = read_count(row["不正解数"], row_number, "不正解数")
            missing = read_count(row["未回答数"], row_number, "未回答数")
            if score + wrong + missing != question_count:
                raise ValueError(f"CSVの{row_number}行目：正解・不正解・未回答の合計が問題数と一致しません。")
        results.append((order, {
            "名前": mask_name(row["表示名"]),
            "点数": score,
            "満点": question_count,
            "グラフ用点数": score / question_count * 100,
            "未回答": unanswered,
        }))
    if not results:
        raise ValueError("CSVに生徒データがありません。")
    results.sort(key=lambda item: item[0])
    return [row for _, row in results], question_count, skipped


def csv_export_name(filename, question_count):
    title = unicodedata.normalize("NFC", Path(filename).stem)
    # Weekly exports prefix the test name with e.g. 第34週_.
    title = re.sub(r"^第[0-9０-９]+週[_＿\s]+", "", title).strip()
    suffix = f"{question_count}問"
    if not title.endswith(suffix):
        title += suffix
    return safe_filename(title)


def create_export(data, filename):
    results, question_count, skipped = parse_export_csv(data)
    name = csv_export_name(filename, question_count)
    graph, _, _ = make_graph(pd.DataFrame(results), name)
    return {
        "files": [
            (f"{name}.txt", "text/plain", make_output_text(results)),
            (f"{name}_グラフ.png", "image/png", graph.getvalue()),
        ],
        "count": len(results),
        "unanswered": sum(row["未回答"] for row in results),
        "skipped": skipped,
    }


def main():
    st.set_page_config(page_title="CSVから名前・正解数抽出", layout="centered")
    st.title("CSVから名前・正解数抽出")
    st.caption("モノグサのCSVを入れて「確認」を押すと、TXTとPNGグラフを作成します。")
    with st.form("csv_export_form"):
        uploaded = st.file_uploader("CSVファイルをドラッグ＆ドロップしてください", type=["csv"])
        submitted = st.form_submit_button("確認", type="primary")

    if submitted:
        st.session_state.pop("csv_export_files", None)
        if uploaded is None:
            st.warning("CSVファイルを選んでください。")
        else:
            try:
                output = create_export(uploaded.getvalue(), uploaded.name)
                st.session_state["csv_export_files"] = output
                html = make_download_html(output["files"], uuid.uuid4().hex)
                if hasattr(st, "iframe"):
                    st.iframe(html, height=1)
                else:
                    components.html(html, height=1)
            except ValueError as exc:
                st.error(str(exc))

    st.caption("Desktopに保存する場合は、ブラウザのダウンロード先をDesktopに設定してください。")
    output = st.session_state.get("csv_export_files")
    if output:
        st.success(f"{output['count']}名分のTXTとPNGを作成しました。")
        if output["skipped"]:
            st.caption(f"数字以外の生徒番号{output['skipped']}件を除外しました。")
        if output["unanswered"]:
            st.caption(f"未回答{output['unanswered']}名は0点で出力し、平均・SDの計算から除外しています。")
        st.caption("自動で保存されない場合は、下のボタンから保存してください。")
        for label, (filename, mime, data) in zip(
            ["TXTを保存", "PNGグラフを保存"], output["files"]
        ):
            st.download_button(label, data=data, file_name=filename, mime=mime)


if __name__ == "__main__":
    main()
