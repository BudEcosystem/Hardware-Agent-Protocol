"""Read the exact released PCB datums and package envelopes with KiCad Python."""
import importlib.util,json
from pathlib import Path
here=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('boards',here.parents[1]/'design/hub-chassis/export_boards.py')
export=importlib.util.module_from_spec(spec);spec.loader.exec_module(export)
data=export.extract('focus-reader')
(here/'review/board-datums.json').write_text(json.dumps(data,separators=(',',':'))+'\n')
