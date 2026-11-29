"""打包入口。

PyInstaller 需要一个脚本文件当入口，而 app/main.py 用的是包内相对导入（from . import ...），
直接拿它当入口会在运行时找不到父包。所以这里只做一件事：把 main 调起来。
"""

from app.main import main

if __name__ == "__main__":
    raise SystemExit(main())
