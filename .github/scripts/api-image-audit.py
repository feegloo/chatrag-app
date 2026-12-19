"""Inspect installed Python distributions inside the deployed API image."""
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path

from packaging.requirements import Requirement

role = os.getenv('CHATRAG_AUDIT_ROLE', 'api')
forbidden = ['chromadb', 'onnxruntime', 'pandas', 'langchain_community', 'pytest', 'torch', 'transformers', 'notebook', 'pip', 'setuptools', 'google.cloud.pubsub_v1']
if role == 'api':
    forbidden.extend(['docx2txt', 'pptx', 'openpyxl', 'xlrd'])
installed_forbidden = [name for name in forbidden if importlib.util.find_spec(name) is not None]
packages = []
dependency_errors = []
for distribution in importlib.metadata.distributions():
    for value in distribution.requires or []:
        requirement = Requirement(value)
        if requirement.marker and not requirement.marker.evaluate({'extra': ''}):
            continue
        try:
            version = importlib.metadata.version(requirement.name)
        except importlib.metadata.PackageNotFoundError:
            dependency_errors.append(f'{distribution.metadata["Name"]} requires {requirement.name}')
            continue
        if requirement.specifier and not requirement.specifier.contains(version, prereleases=True):
            dependency_errors.append(f'{distribution.metadata["Name"]} requires {requirement}, found {version}')
    files = distribution.files or []
    size = sum(path.stat().st_size for file in files if (path := Path(distribution.locate_file(file))).is_file())
    packages.append({'name':distribution.metadata['Name'], 'version':distribution.version, 'bytes':size})
print('API_PYTHON_INVENTORY=' + json.dumps({'role':role, 'forbidden_installed':installed_forbidden, 'package_count':len(packages), 'package_file_bytes':sum(p['bytes'] for p in packages), 'packages':sorted(packages,key=lambda p:-p['bytes'])}))
assert not installed_forbidden, installed_forbidden

assert not dependency_errors, dependency_errors
assert not any(p['name'].startswith(('opentelemetry-exporter-', 'opentelemetry-instrumentation')) for p in packages)
print('API_DEPENDENCY_CHECK_OK')
assert not Path('/app/backend/node_modules/@google-cloud/pubsub').exists()
