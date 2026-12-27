"""One explicit configuration and source identity for every physics caller."""
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path

CHECKER_VERSION='2026.12.25.1'
DEFAULT_PROFILE='centimeter'

@dataclass(frozen=True)
class PhysicsProfile:
    name: str
    penetration: float
    floor_penetration: float
    gravity_contact: float
    attachment_contact: float
    support_margin: float=.03
    boundary_margin: float=.02

PROFILES={
    'centimeter':PhysicsProfile('centimeter',.01,.01,.01,.01),
    'legacy_mm':PhysicsProfile('legacy_mm',.002,.006,.008,.02),
}

def resolve_profile(name=None):
    name=DEFAULT_PROFILE if name is None else name
    if not isinstance(name,str) or name not in PROFILES:
        raise ValueError('Unknown physics profile: '+repr(name))
    return PROFILES[name]

class ConfiguredOperator:
    """A call-local view; never mutate registered Blender operator properties."""
    def __init__(self,op,profile):
        self._op=op
        self.PENETRATION_TOL=profile.penetration
        self.FLOOR_PENETRATION_TOL=profile.floor_penetration
        self.FLOATING_TOL=profile.gravity_contact
        self.WALL_CONTACT_TOL=profile.attachment_contact
        self.SUPPORT_MARGIN=profile.support_margin
        self.BOUNDARY_MARGIN=profile.boundary_margin

    def __getattr__(self,name):return getattr(self._op,name)

def _source_hashes():
    root=Path(__file__).resolve().parent
    files=[root/'__init__.py',*sorted(root.glob('physics_*.py'))]
    return {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in files}

_LOADED_SOURCE_HASHES=_source_hashes()

def resolve_acceptance(profile, acceptance=None):
    if acceptance is None:
        return 'strict' if profile.name == 'legacy_mm' else 'basic'
    if acceptance not in ('strict', 'basic') or (
            profile.name == 'legacy_mm' and acceptance != 'strict'):
        raise ValueError(f'Unsupported physics acceptance {acceptance!r} for {profile.name}')
    return acceptance


def checker_info(profile=None, *, acceptance=None):
    selected=resolve_profile(profile)
    acceptance=resolve_acceptance(selected, acceptance)
    root=Path(__file__).resolve().parent
    hashes=_source_hashes()
    if hashes!=_LOADED_SOURCE_HASHES:
        raise RuntimeError('Physics source files changed after loading; restart Blender before checking.')
    # Stable across machines; absolute paths excluded from content identity.
    fingerprint=hashlib.sha256(json.dumps(hashes,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return {'version':CHECKER_VERSION,'profile':selected.name,'acceptance':acceptance,
            'thresholds_m':{k:v for k,v in asdict(selected).items() if k!='name'},
            'source_sha256':fingerprint,'source_files':hashes,'package_path':str(root)}
