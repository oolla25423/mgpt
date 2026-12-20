"""Install into a project venv. No global modifications or model downloads."""
import argparse, os, sys, subprocess, venv
from pathlib import Path
from core.storage import ROOT
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--install',action='store_true',help='create .venv and install optional packages')
    p.add_argument('--vk',action='store_true',help='also install vk-api, no live connection')
    p.add_argument('--offline',action='store_true',help='use existing packages only')
    p.add_argument('--smoke',action='store_true',help='also contact local Ollama using baseline')
    a=p.parse_args()
    if sys.version_info<(3,10) or sys.maxsize<2**32:raise SystemExit('Use Python 3.11 or 3.12 x64')
    os.chdir(ROOT)
    py=ROOT/'.venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    if a.install and a.offline:raise SystemExit('Choose either --offline or --install')
    if a.install and not py.exists():venv.create(ROOT/'.venv',with_pip=True)
    if not py.exists():py=Path(sys.executable)
    env={**os.environ,'PYTHONUTF8':'1','PYTHONIOENCODING':'utf-8'}
    def run(*cmd):
        print('>',py,*cmd,flush=True)
        subprocess.run([str(py),*cmd],check=True,env=env)
    if a.install:
        req=['-r','requirements.txt','-r','planner-requirements.txt']
        if a.vk:req+=['-r','vk-requirements.txt']
        run('-m','pip','install',*req)
        run('-m','pip','check')
    run('ops.py','doctor')
    run('ops.py','validate')
    run('-m','unittest','discover','-v')
    run('check_corpus.py')
    if a.install:run('ops.py','plan','--file','examples/plan.json')
    if a.smoke:run('ops.py','smoke')
    print('Local checks finished. Check skips, model responses and hardware separately.')
if __name__=='__main__':main()
