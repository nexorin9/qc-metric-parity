#!/usr/bin/env python3
"""临床事件数据集获取（T18）：优先下载，离线自动降级为本地合成。

两条路径产出同一张 schema 的四张 CSV：patients / encounters / diagnoses / orders。
合成路径固定随机种子、固定行序与固定换行符，同一 ``--seed`` 两次运行逐字节一致；
表内只有去标识化主键，不含姓名、证件号、电话等可识别信息。

下载路径由 ``QC_METRIC_DATASET_URL`` 配置（期望为一个 zip，内含四张同名 CSV，
列名与 ``EXPECTED_COLUMNS`` 一致）；超时由 ``QC_METRIC_DATASET_TIMEOUT`` 配置。
任何一步失败都打印错误码与处置提示，然后走合成分支，**绝不异常退出**。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import os
import random
import sys
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_PATH = PROJECT_ROOT / "src"
if str(SRC_PATH) not in sys.path:
    sys.path.insert(0, str(SRC_PATH))

from qc_metric_parity.common.errors import OutputError, QcMetricParityError  # noqa: E402

DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "tests" / "samples" / "synthetic"
ENV_URL = "QC_METRIC_DATASET_URL"
ENV_TIMEOUT = "QC_METRIC_DATASET_TIMEOUT"
DEFAULT_TIMEOUT_SECONDS = 5.0

ENCOUNTER_COUNT = 2400
DEPARTMENT_COUNT = 24
PATIENT_COUNT = 1800
PERIOD = "2026-09"

PATIENT_COLUMNS: tuple[str, ...] = ("patient_id", "gender", "birth_year", "period")
ENCOUNTER_COLUMNS: tuple[str, ...] = (
    "enc_id",
    "patient_id",
    "dept_name",
    "period",
    "days_in_hospital",
    "needs_supplement",
    "transfer_in",
    "admission_date",
    "discharge_date",
)
DIAGNOSIS_COLUMNS: tuple[str, ...] = ("diag_id", "enc_id", "icd10", "diag_role", "diag_seq")
ORDER_COLUMNS: tuple[str, ...] = ("order_id", "enc_id", "order_type", "order_date")
EXPECTED_COLUMNS: dict[str, tuple[str, ...]] = {
    "patients": PATIENT_COLUMNS,
    "encounters": ENCOUNTER_COLUMNS,
    "diagnoses": DIAGNOSIS_COLUMNS,
    "orders": ORDER_COLUMNS,
}
CSV_FILENAMES: dict[str, str] = {
    "patients": "patients.csv",
    "encounters": "encounters.csv",
    "diagnoses": "diagnoses.csv",
    "orders": "orders.csv",
}

DEPARTMENTS: tuple[str, ...] = (
    "呼吸内科", "心血管内科", "消化内科", "神经内科", "内分泌科", "肾内科",
    "血液科", "风湿免疫科", "感染科", "普通外科", "骨科", "神经外科",
    "胸外科", "泌尿外科", "妇科", "产科", "儿科", "眼科",
    "耳鼻喉科", "口腔科", "皮肤科", "肿瘤科", "急诊科", "康复科",
)
ICD10_CODES: tuple[str, ...] = (
    "I10", "I25", "J18", "J45", "K29", "K80", "E11", "E78",
    "M54", "N39", "R51", "Z00", "F32", "G43", "L20", "H10",
)
ORDER_TYPES: tuple[str, ...] = ("检查", "检验", "用药")


def _write_csv(path: Path, columns: Sequence[str], rows: Sequence[Sequence[object]]) -> None:
    """按固定列序与 LF 换行写一张表，保证同种子逐字节一致。"""
    try:
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(columns)
            writer.writerows(rows)
    except OSError as exc:
        raise OutputError(
            f"数据集落盘失败：{path}（{exc}）",
            code="E_OUTPUT_WRITE",
            hint="请检查 --out-dir 指向的目录是否存在且可写",
        ) from exc


def generate_synthetic(seed: int, out_dir: Path) -> dict[str, object]:
    """用 Synthea 风格生成四张脱敏临床事件表，返回统计信息。"""
    rng = random.Random(seed)
    out_dir.mkdir(parents=True, exist_ok=True)

    patient_rows: list[list[object]] = []
    for index in range(1, PATIENT_COUNT + 1):
        patient_rows.append(
            [
                f"P{index:06d}",
                rng.choice(("男", "女")),
                rng.randint(1935, 2005),
                PERIOD,
            ]
        )

    encounter_rows: list[list[object]] = []
    diagnosis_rows: list[list[object]] = []
    order_rows: list[list[object]] = []
    diag_seq = 0
    order_seq = 0
    for index in range(1, ENCOUNTER_COUNT + 1):
        enc_id = f"E{index:06d}"
        patient_id = f"P{rng.randint(1, PATIENT_COUNT):06d}"
        dept_name = DEPARTMENTS[(index - 1) % DEPARTMENT_COUNT]
        days = rng.randint(1, 21)
        admission_day = rng.randint(1, 28)
        discharge_day = min(30, admission_day + days)
        encounter_rows.append(
            [
                enc_id,
                patient_id,
                dept_name,
                PERIOD,
                days,
                rng.randint(0, 1),
                rng.randint(0, 1),
                f"{PERIOD}-{admission_day:02d}",
                f"{PERIOD}-{discharge_day:02d}",
            ]
        )

        # 每诊 2 或 3 条诊断：平均 2.5 条，满足「平均每诊 ≥2」。
        diag_count = 2 + rng.randrange(2)
        for position in range(1, diag_count + 1):
            diag_seq += 1
            role = ("首页主诊断", "住院首诊", "伴随诊断")[position - 1]
            diagnosis_rows.append(
                [
                    f"D{diag_seq:07d}",
                    enc_id,
                    rng.choice(ICD10_CODES),
                    role,
                    position,
                ]
            )

        for position in range(1, 1 + rng.randint(1, 3)):
            order_seq += 1
            order_rows.append(
                [
                    f"O{order_seq:07d}",
                    enc_id,
                    rng.choice(ORDER_TYPES),
                    f"{PERIOD}-{rng.randint(1, 30):02d}",
                ]
            )

    tables = {
        "patients": patient_rows,
        "encounters": encounter_rows,
        "diagnoses": diagnosis_rows,
        "orders": order_rows,
    }
    for name, rows in tables.items():
        _write_csv(out_dir / CSV_FILENAMES[name], EXPECTED_COLUMNS[name], rows)

    return {
        "seed": seed,
        "encounters": len(encounter_rows),
        "departments": len({row[2] for row in encounter_rows}),
        "diagnoses": len(diagnosis_rows),
        "avg_diagnoses": len(diagnosis_rows) / len(encounter_rows),
        "orders": len(order_rows),
        "patients": len(patient_rows),
    }


def _read_zip_table(archive: zipfile.ZipFile, name: str) -> list[list[object]]:
    """从下载包里读取一张表，列序按 schema 重排；列不齐即整包失败。"""
    member = CSV_FILENAMES[name]
    if member not in archive.namelist():
        raise QcMetricParityError(
            f"下载包缺少 {member}",
            code="E_DATA_SCHEMA",
            hint="请确认下载地址指向包含四张标准 CSV 的 zip",
        )
    raw = archive.read(member).decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(raw))
    columns = EXPECTED_COLUMNS[name]
    if reader.fieldnames is None or set(columns) - set(reader.fieldnames):
        raise QcMetricParityError(
            f"下载包 {member} 缺列：{sorted(set(columns) - set(reader.fieldnames or ()))}",
            code="E_DATA_SCHEMA",
            hint="下载数据集的列须与本地 schema 一致；请换镜像或走本地合成分支",
        )
    return [[row[column] for column in columns] for row in reader]


def try_download(url: str, timeout: float, out_dir: Path) -> bool:
    """尝试下载并归一化四张表；失败一律返回 False，由调用方降级。"""
    if not url:
        print(f"[INFO] [E_CONFIG_MISSING] 未配置 {ENV_URL}，跳过下载，走本地合成分支。")
        print(f"       提示: 如需使用公开数据集，请先设置 {ENV_URL} 为 zip 下载地址。")
        return False
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            if status != 200:
                raise QcMetricParityError(
                    f"下载返回 HTTP {status}",
                    code="E_DATA_DOWNLOAD",
                    hint="请检查下载地址是否有效，或改走本地合成分支",
                )
            payload = response.read()
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            tables = {name: _read_zip_table(archive, name) for name in EXPECTED_COLUMNS}
        out_dir.mkdir(parents=True, exist_ok=True)
        for name, rows in tables.items():
            if not rows:
                raise QcMetricParityError(
                    f"下载包 {CSV_FILENAMES[name]} 为空表",
                    code="E_DATA_SCHEMA",
                    hint="请换一个非空的数据集地址，或走本地合成分支",
                )
            _write_csv(out_dir / CSV_FILENAMES[name], EXPECTED_COLUMNS[name], rows)
    except (OSError, ValueError, zipfile.BadZipFile, UnicodeDecodeError, QcMetricParityError) as exc:
        print(f"[WARN] [E_DATA_DOWNLOAD] 下载路径不可用（{exc}），自动降级为本地合成。")
        print("       提示: 离线环境属预期情况；如需排查请检查 URL / 超时 / zip 内容。")
        return False
    print(f"[INFO] 下载路径成功：{url}（四张表已归一化为本地 schema）。")
    return True


def checksum(out_dir: Path) -> str:
    """按固定文件名顺序计算四张 CSV 的合并校验和，供两次运行比对。"""
    digest = hashlib.sha256()
    for name in CSV_FILENAMES.values():
        digest.update((out_dir / name).read_bytes())
    return digest.hexdigest()


def main(argv: Sequence[str] | None = None) -> int:
    """命令行入口：下载优先，失败降级合成；打印规模、耗时与校验和。"""
    parser = argparse.ArgumentParser(description="生成/下载脱敏临床事件数据集（T18）")
    parser.add_argument("--seed", type=int, default=42, help="随机种子，默认 42")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"输出目录，默认 {DEFAULT_OUTPUT_DIR}",
    )
    args = parser.parse_args(argv)

    try:
        timeout = float(os.environ.get(ENV_TIMEOUT, str(DEFAULT_TIMEOUT_SECONDS)))
        if timeout <= 0:
            raise ValueError("超时必须为正数")
    except ValueError as exc:
        print(
            f"[ERROR] [E_CONFIG_MISSING] {ENV_TIMEOUT} 取值非法：{exc}；"
            "提示: 请设置为正数秒值（如 5）。"
        )
        return 2

    url = os.environ.get(ENV_URL, "").strip()
    out_dir: Path = args.out_dir
    started = time.perf_counter()
    downloaded = try_download(url, timeout, out_dir)
    if not downloaded:
        stats = generate_synthetic(args.seed, out_dir)
    else:
        stats = {
            "seed": args.seed,
            "encounters": "-",
            "departments": "-",
            "diagnoses": "-",
            "avg_diagnoses": "-",
            "orders": "-",
            "patients": "-",
        }
    elapsed = time.perf_counter() - started
    print(
        f"[INFO] 数据生成耗时 {elapsed:.3f} s；路径="
        f"{'下载' if downloaded else '本地合成'}；seed={args.seed}"
    )
    print(
        f"[INFO] 规模：encounters={stats['encounters']} depts={stats['departments']} "
        f"diagnoses={stats['diagnoses']} avg_diagnoses/encounter={stats['avg_diagnoses']} "
        f"orders={stats['orders']} patients={stats['patients']}"
    )
    print(f"[INFO] sha256={checksum(out_dir)}（目录：{out_dir}）")
    return 0


if __name__ == "__main__":  # pragma: no cover - 命令行入口
    try:
        raise SystemExit(main())
    except OutputError as exc:
        print(f"[ERROR] [{exc.code}] {exc.message}；提示: {exc.hint}")
        raise SystemExit(1) from exc
