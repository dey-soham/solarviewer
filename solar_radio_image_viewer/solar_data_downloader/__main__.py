"""python -m solar_radio_image_viewer.solar_data_downloader: the command line;
without any option, on a terminal, a menu that asks for them."""

import sys

if len(sys.argv) == 1 and sys.stdin.isatty():
    from .solar_data_downloader_cli import main
else:
    from .solar_data_downloader import main

sys.exit(main())
