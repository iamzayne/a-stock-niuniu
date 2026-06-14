"""
niuniu —— A 股牛牛命令行入口

用法：
    niuniu serve [--host 0.0.0.0] [--port 8000] [--no-reload]
        启动 Web 服务

    niuniu diagnose 600519 [000001 ...] [--pdf out.pdf]
        命令行诊股，可选导出 PDF（不指定时只打印 JSON 摘要到 stdout）

    niuniu allocate --budget 100000 --codes 600519,000001,300750 [--pdf out.pdf]
        命令行跑资产配置（含三档仓位）

    niuniu version
        显示版本号
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

# 尝试加载 .env（如果安装了 python-dotenv）
try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent / ".env")
except ImportError:
    pass

__version__ = "1.0.0"


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn
    uvicorn.run(
        "main:app",
        host=args.host,
        port=args.port,
        reload=not args.no_reload,
    )
    return 0


async def _run_diagnose(codes: list[str], budget: float | None,
                        pdf_path: str | None) -> dict:
    from api.routes import diagnose, _last_result  # noqa: F401
    from api.schemas import DiagnoseRequest

    req = DiagnoseRequest(stock_codes=codes, total_capital=budget)
    result = await diagnose(req)
    payload = result.model_dump() if hasattr(result, "model_dump") else result.dict()

    if pdf_path:
        from export.pdf_export import render_pdf
        from api.routes import _last_result as last
        out_path = render_pdf(last)
        Path(pdf_path).write_bytes(Path(out_path).read_bytes())
        print(f"PDF 已导出: {pdf_path}", file=sys.stderr)

    return payload


def cmd_diagnose(args: argparse.Namespace) -> int:
    codes = [c.strip() for c in args.codes if c.strip()]
    if not codes:
        print("错误：至少传入一只股票代码", file=sys.stderr)
        return 1
    payload = asyncio.run(_run_diagnose(codes, budget=None, pdf_path=args.pdf))
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0


def cmd_allocate(args: argparse.Namespace) -> int:
    codes = [c.strip() for c in args.codes.split(",") if c.strip()]
    if not codes:
        print("错误：--codes 至少传一只股票", file=sys.stderr)
        return 1
    if args.budget <= 0:
        print("错误：--budget 必须 > 0", file=sys.stderr)
        return 1
    payload = asyncio.run(_run_diagnose(codes, budget=args.budget, pdf_path=args.pdf))
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0


def cmd_version(args: argparse.Namespace) -> int:
    print(f"niuniu {__version__}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="niuniu",
        description="A 股牛牛 — 本地诊股 + 资产配置 CLI",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("serve", help="启动 Web 服务")
    sp.add_argument("--host", default="0.0.0.0")
    sp.add_argument("--port", type=int, default=8000)
    sp.add_argument("--no-reload", action="store_true", help="关闭 --reload（生产用）")
    sp.set_defaults(func=cmd_serve)

    dp = sub.add_parser("diagnose", help="命令行诊股")
    dp.add_argument("codes", nargs="+", help="股票代码（可多个，空格分隔）")
    dp.add_argument("--pdf", default=None, help="导出 PDF 到指定路径")
    dp.set_defaults(func=cmd_diagnose)

    ap = sub.add_parser("allocate", help="命令行跑资产配置")
    ap.add_argument("--budget", type=float, required=True, help="总资金（元）")
    ap.add_argument("--codes", required=True, help="股票代码（逗号分隔）")
    ap.add_argument("--pdf", default=None, help="导出 PDF 到指定路径")
    ap.set_defaults(func=cmd_allocate)

    vp = sub.add_parser("version", help="显示版本")
    vp.set_defaults(func=cmd_version)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
