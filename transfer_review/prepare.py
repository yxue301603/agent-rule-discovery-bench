"""Prepare or verify external source material only. Network requires explicit --fetch."""
import argparse
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile, BadZipFile
import subprocess

from .checks.common import digest, index, require
from .review import TASKS

ASLIB_REV = '551b22beef8df17de59286b4822ef720e0aa4d6f'
M4_REV = '6c1067e5a57161249b17289a565178dc7a3fb3ca'
M4_RAR = 'beb03737f329449cee17627cf31eed9637416a35b656568702c6fdb6ab607895'
AGENTIC_SHA = 'a89ce87552fd25a20ba9ce571052038659edd1e00e8ec063d42a1e02bd7e4481'
RAW = 'https://raw.githubusercontent.com/'


def checked(path, expected):
    if callable(expected):
        expected(path)
    else:
        require(digest(path)==expected,'Unexpected digest for '+path.name)


def obtain(path, url, expected, fetch):
    """Only publish after checking. Never overwrite an existing input."""
    if path.is_file():
        checked(path,expected)
        return
    require(fetch,'Missing '+str(path)+' (offline). Provide the file or use --fetch.')
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp)/path.name
        with urlopen(url,timeout=300) as incoming, staged.open('xb') as stream:
            shutil.copyfileobj(incoming,stream)
        checked(staged,expected)
        with path.open('xb') as dest, staged.open('rb') as src:
            shutil.copyfileobj(src,dest)
        checked(path,expected)


def unpack_macro(archive, root, revision):
    """Only unpack the exact reviewed release. Work in a fresh staging directory."""
    from protocols.agentic_bbo.run import family_contract
    checked(archive,AGENTIC_SHA)
    with ZipFile(archive) as z, TemporaryDirectory(dir=root.parent) as tmp:
        target = Path(tmp)/('agentic-bbo-'+revision)
        for member in z.namelist():
            require((Path(tmp)/member).resolve().is_relative_to(target.resolve()),'Invalid archive path')
        z.extractall(tmp)
        family_contract(target,'BBOPlace')
        require(not root.exists(),'Use a clean upstream directory')
        target.rename(root)


def unpack_reference(archive, target, fingerprint):
    """Only read the CSV from the pinned RAR, using a locally installed reader."""
    checked(archive,M4_RAR)
    for utility in ('7zz','7z','unrar','bsdtar','tar'):
        exe = shutil.which(utility)
        if exe is None:
            continue
        if utility in ('7zz','7z'):
            args = ['e','-so',str(archive),'submission-Naive2.csv']
        elif utility=='unrar':
            args = ['p','-inul',str(archive),'submission-Naive2.csv']
        else:
            args = ['-xOf',str(archive),'submission-Naive2.csv']
        result = subprocess.run([exe,*args],stdin=subprocess.DEVNULL,capture_output=True)
        from .review import sha
        if result.returncode==0 and sha(result.stdout)==fingerprint:
            with target.open('xb') as stream:
                stream.write(result.stdout)
            return
    raise ValueError('Extract submission-Naive2.csv unchanged from '+str(archive)+
                     ' beside it with a RAR-capable tool, then re-run the offline check.')


def prepare(task, root, *, fetch):
    require(task in TASKS and type(fetch) is bool,'Task and explicit fetch mode required')
    root = root.resolve()
    where = root/task
    sources = {r['input'].split('/')[-1]:r['sha256'] for r in index('sources')}
    if task=='macro':
        from protocols.agentic_bbo.run import family_contract, REV
        upstream = where/'upstream'
        if not upstream.exists():
            archive = where/'agentic.zip'
            obtain(archive,'https://codeload.github.com/lamda-bbo/agentic-bbo/zip/'+REV,AGENTIC_SHA,fetch)
            unpack_macro(archive,upstream,REV)
        family_contract(upstream,'BBOPlace')
    elif task=='alchemy':
        from protocols.alchemy import assets
        assets.check_dependencies()
        if (where/'cache'/assets.RELEASE).is_dir():
            assets.validate(where/'cache'/assets.RELEASE)
        else:
            obtain(where/'dm_alchemy.zip',assets.URL,assets.ZIP_SHA256,fetch)
            assets.prepare(where/'cache',where/'dm_alchemy.zip')
        obtain(where/'agent_events.tar.gz',assets.EVENTS_URL,assets.EVENTS_SHA256,fetch)
    elif task=='hpob':
        from protocols.hpob.run import prepare as hpob
        hpob(where,fetch,all_splits=True)
    elif task=='boptest':
        from protocols.boptest import run
        if fetch:
            run.fetch(where)
        run.schedule(where)
    elif task=='nab':
        from .checks.nab import check_archive, REV
        obtain(where/'nabsrc.zip','https://codeload.github.com/numenta/NAB/zip/'+REV,
               check_archive,fetch)
    elif task=='aslib':
        from .checks.folds import INPUTS
        for name,h in INPUTS.items():
            url = RAW+'coseal/aslib_data/'+ASLIB_REV+'/SAT12-INDU/'+name.removeprefix('SAT12-INDU_')
            obtain(where/name,url,h,fetch)
    elif task=='movielens':
        obtain(where/'ml-100k-selection.zip','https://files.grouplens.org/datasets/movielens/ml-100k.zip',
               sources['ml-100k-selection.zip'],fetch)
    elif task=='m4':
        from .checks.m4 import PERIODS, REFERENCE_SHA
        base = RAW+'Mcompetitions/M4-methods/'+M4_REV+'/'
        for frequency in PERIODS:
            name = frequency+'Train.csv'
            obtain(where/name,base+'Dataset/Train/'+frequency+'-train.csv',sources[name],fetch)
        reference = where/'submission-Naive2.csv'
        if not reference.exists():
            archive = where/'submission-Naive2.rar'
            obtain(archive,base+'Point%20Forecasts/submission-Naive2.rar',M4_RAR,fetch)
            unpack_reference(archive,reference,REFERENCE_SHA)
        checked(reference,REFERENCE_SHA)
    elif task=='bbob':
        from protocols.bbob.run import versions
        versions()
    elif task=='pbo':
        from importlib.metadata import version
        require(version('ioh')=='0.4.2','Install the pinned ioh package')
    else:
        raise ValueError('Missing preparation method')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cache',type=Path,required=True,help='Dedicated data directory outside the public source tree')
    p.add_argument('--tasks',choices=TASKS,nargs='+',required=True)
    p.add_argument('--fetch',action='store_true',help='Download missing benchmark inputs only')
    args=p.parse_args()
    errors=[]
    for task in args.tasks:
        try:
            prepare(task,args.cache,fetch=args.fetch)
            print(task,'inputs verified')
        except (ValueError,ImportError,OSError,BadZipFile,KeyError,RuntimeError) as exc:
            print(task,'not ready:',exc)
            errors.append(task)
    if errors:
        p.exit(1,'Incomplete: '+', '.join(errors)+'\n')


if __name__=='__main__':
    main()
