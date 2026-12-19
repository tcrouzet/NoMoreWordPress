#!/usr/bin/env python3

import sqlite3

from export_pdf import main


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        raise SystemExit(str(error))
