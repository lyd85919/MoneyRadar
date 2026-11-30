"""支持 ``python -m moneyradar`` 直接运行。"""

from moneyradar.cli import main

if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
