import re
import io
import numpy as np
import pandas as pd
import streamlit as st
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm

st.set_page_config(
    page_title="名前・正解数抽出",
    layout="centered"
)

st.title("名前・正解数抽出アプリ")

uploaded_file = st.file_uploader(
    "txt または csv ファイルをドラッグ＆ドロップしてください",
    type=["txt", "csv"]
)

pasted_text = st.text_area(
    "または、ここにデータを直接コピペしてください",
    height=300
)


def read_file(uploaded_file):
    raw = uploaded_file.read()

    for enc in ["utf-8-sig", "utf-8", "cp932", "shift_jis"]:
        try:
            return raw.decode(enc)
        except Exception:
            pass

    return raw.decode("utf-8", errors="ignore")


def extract_quiz_metadata(text):
    """画面コピーから小テスト名と問題数を推定する。"""
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    lines = [line for line in lines if line]

    ignored = {
        "monoxer", "モノグサ", "小テスト", "テスト結果", "成績",
        "学習履歴", "生徒一覧", "受験者一覧", "結果一覧"
    }
    title = ""
    for line in lines:
        normalized = line.lower().strip("：:・ ")
        if normalized in ignored or re.fullmatch(r"\d{6,10}", line):
            continue
        if re.fullmatch(r"\d+\s*問", line):
            continue
        title = line
        break

    question_count = None
    count_patterns = [
        r"(?:問題数|出題数|全問数)\s*[:：]?\s*(\d{1,3})\s*問?",
        r"全\s*(\d{1,3})\s*問",
        r"^(\d{1,3})\s*問$",
    ]
    for pattern in count_patterns:
        for line in lines[:40]:
            match = re.search(pattern, line)
            if match:
                candidate = int(match.group(1))
                if 1 <= candidate <= 300:
                    question_count = candidate
                    break
        if question_count is not None:
            break

    if question_count is None:
        denominators = []
        for line in lines:
            match = re.search(r"(\d+)\s*/\s*(\d+)", line)
            if match:
                denominator = int(match.group(2))
                if 1 <= denominator <= 300 and denominator != 100:
                    denominators.append(denominator)
        if denominators:
            question_count = max(set(denominators), key=denominators.count)

    return title or "小テスト", question_count


def make_output_basename(title, question_count):
    title = re.sub(r'[\\/:*?"<>|]+', "_", title).strip(" ._")
    title = title[:100] or "小テスト"
    return f"{title}_{question_count}問"


def mask_name(name):
    name = re.sub(r"\s+", " ", name.strip())
