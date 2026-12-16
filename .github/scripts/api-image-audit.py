"""Inspect installed Python distributions inside the deployed API image."""
import importlib.metadata
import importlib.util
import json
from pathlib import Path

forbidden = ['chromadb', 'onnxruntime', 'pandas', 'docx2txt', 'pptx', 'openpyxl', 'langchain_community', 'pytest', 'torch', 'transformers', 'notebook']
installed_forbidden = [name for name in forbidden if importlib.util.find_spec(name) is not None]
packages = []
for distribution in importlib.metadata.distributions():
    files = distribution.files or []
    size = sum(path.stat().st_size for file in files if (path := Path(distribution.locate_file(file))).is_file())
    packages.append({'name':distribution.metadata['Name'], 'version':distribution.version, 'bytes':size})
print('API_PYTHON_INVENTORY=' + json.dumps({'forbidden_installed':installed_forbidden, 'package_count':len(packages), 'package_file_bytes':sum(p['bytes'] for p in packages), 'packages':sorted(packages,key=lambda p:-p['bytes'])}))
assert not installed_forbidden, installed_forbidden
