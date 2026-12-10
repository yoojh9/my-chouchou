#!/bin/bash
set -e
cd "$(dirname "$0")"

# python3 crawl_page.py "https://i54.co.kr/product/list.html?cate_no=2513&sort_method=5#Product_ListMenu" --end-page 33

echo
echo "====================="
echo
python3 convert_excel.py data/page_crawl_2026-12-09.xlsx --clean-thumbnails --duplicate refresh
echo
echo "====================="
echo
# python3 convert_excel.py data/2026-12-06.xlsx --duplicate always
echo
echo "====================="
echo
python3 convert_excel.py --purge 2026-10-09
echo
echo "====================="
echo
python3 check_broken_thumbnails.py --workers 3
echo
echo "====================="
echo
