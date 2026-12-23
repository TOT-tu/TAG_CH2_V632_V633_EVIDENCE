"""Read-only C1 wrapper. Never manufactures an online frozen snapshot."""
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'verification'))
import validate_c1_problem as c1


def freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({k: freeze(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(freeze(v) for v in value)
    return value


def plain(value):
    if isinstance(value, (dict, MappingProxyType)):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [plain(v) for v in value]
    return value


def source_fence(path):
    result = {}
    for name in (*c1.FILES, 'problem_manifest.json', 'validation_report.json'):
        file = path / name
        c1.require(file.is_file() and not file.is_symlink(), 'C1_INPUT_INVALID: unsafe ' + name)
        stat = file.stat()
        result[name] = (stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns,
                        c1.sha(file.read_bytes()))
    return result


@dataclass(frozen=True)
class VerifiedC1Problem:
    directory: Path
    problem_id: str
    manifest: object
    loaded: object
    planner: object
    occupancy: bytes
    raw_costmap: bytes
    fence: object

    def assert_source_unchanged(self):
        c1.require(source_fence(self.directory) == dict(self.fence),
                   'C1_INPUT_CHANGED_DURING_LOAD_OR_RUN')


def read_c1_problem(path):
    path = Path(path)
    c1.require(path.is_dir() and not path.is_symlink(), 'C1_INPUT_INVALID: unsafe directory')
    before = source_fence(path)
    loaded = c1.load_problem(path, check_hashes=True, require_report=True)
    manifest = c1.strict_json(path / 'problem_manifest.json')
    planner = c1.strict_json(path / 'planner_configuration.json')
    occupancy = (path / 'occupancy_grid.bin').read_bytes()
    raw = (path / 'raw_costmap.bin').read_bytes()
    after = source_fence(path)
    c1.require(before == after, 'C1_INPUT_CHANGED_DURING_LOAD_OR_RUN')
    c1.require(all(after[n][-1] == h for n, h in manifest['file_sha256'].items()),
               'C1_INPUT_INVALID: retained bytes not bound to manifest')
    c1.require(manifest['problem_id'] == loaded['problem_id'], 'C1_INPUT_INVALID: ID changed')
    return VerifiedC1Problem(path.resolve(), loaded['problem_id'], freeze(manifest),
                             freeze(loaded), freeze(planner), occupancy, raw, freeze(after))
