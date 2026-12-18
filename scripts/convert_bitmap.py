import re, sys, glob, os, shutil

src, dst = sys.argv[1], sys.argv[2]
os.makedirs(dst, exist_ok=True)
arr = re.compile(r'(array(?:\[\d+\])+)\s*$')
HDR = '<logical path to access transistor> <x-dimm> <y-dimm> <array[ysel][row][io]>\n'

for f in glob.glob(os.path.join(src, '*.bitmap')):
    n = bad = 0
    with open(f) as i, open(os.path.join(dst, os.path.basename(f)), 'w', newline='\n') as o:
        o.write(HDR)
        for line in i:
            if line.startswith('#') or not line.strip():
                continue
            p = [x.strip() for x in line.split(',')]
            m = arr.search(p[-2]) if len(p) >= 8 else None
            if not m:
                bad += 1
                continue
            llx, lly = p[-1].split(':')[:2]
            o.write(f'{p[-3]} {llx} {lly} {m.group(1)}\n')
            n += 1
    print(os.path.basename(f), n, 'bad', bad)
for f in glob.glob(os.path.join(src, '*.list')):
    shutil.copy(f, dst)
