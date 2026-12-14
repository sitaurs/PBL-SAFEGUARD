#!/usr/bin/env python3
"""Rebuild the matching ESP-IDF lwIP archive with a larger TCP sender buffer.

Uses the SDK headers/toolchain from the installed Arduino package. All archive
members are rebuilt; the original precompiled SDK is never overwritten.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess


def run(args, **kw):
    return subprocess.check_output([str(x) for x in args], stderr=subprocess.STDOUT, **kw)


def build(idf, packages, output, size):
    idf, packages, output = Path(idf).resolve(), Path(packages).resolve(), Path(output).resolve()
    sdk = packages/'framework-arduinoespressif32-esp32s3-libs'
    cc = packages/'toolchain-xtensa-esp-elf/bin/xtensa-esp32s3-elf-gcc'
    ar = cc.with_name('xtensa-esp32s3-elf-ar')
    version = run(['git','-C',idf,'rev-parse','HEAD']).decode().strip()
    if version != 'b774170ff46c393eeb5e495ea37936038d3f4f4f':
        raise RuntimeError('ESP-IDF source must match Arduino SDK v5.5.5 b774170ff46')
    src = idf/'components/lwip'
    # ABI-critical headers must match the installed SDK before linking against it.
    for relative in ['lwip/src/include/lwip/tcp.h','lwip/src/include/lwip/api.h','port/include/lwipopts.h']:
        if (src/relative).read_bytes() != (sdk/'include/lwip'/relative).read_bytes():
            raise RuntimeError('SDK/source mismatch: '+relative)
    if not 5744 <= size <= 65535:
        raise ValueError('supported TCP buffer range: 5744..65535 bytes')
    output.mkdir(parents=True, exist_ok=True)
    override=output/'tcp_config.h'
    override.write_text('#include "sdkconfig.h"\n#undef CONFIG_LWIP_TCP_SND_BUF_DEFAULT\n'
                        '#define CONFIG_LWIP_TCP_SND_BUF_DEFAULT %d\n' % size)
    names=run([ar,'t',sdk/'lib/liblwip.a']).decode().splitlines()
    candidates={}
    for p in sorted(src.rglob('*.c')):
        relative = p.relative_to(src).as_posix()
        if relative.startswith(('apps/', 'port/', 'lwip/src/')):
            candidates.setdefault(p.name,[]).append(p)
    selected=[];seen={}
    for name in names:
        base=name.removesuffix('.obj')
        paths=candidates.get(base,[])
        if base=='sntp.c':
            paths=[src/'apps/sntp/sntp.c',src/'lwip/src/apps/sntp/sntp.c']
        index=seen.get(base,0);seen[base]=index+1
        if not paths or index>=len(paths):raise RuntimeError('source not found: '+name)
        p=paths[index]
        selected.append((p,output/str(len(selected))/name))
    # Keep sdkconfig/layout unchanged except sender limits; library flags provide
    # the same Xtensa ABI, FreeRTOS and ESP-IDF include paths as the Arduino build.
    flags=[cc,'@'+str(sdk/'flags/c_flags'),'@'+str(sdk/'flags/defines'),'-Os',
           '-DESP_LWIP_COMPONENT_BUILD','-DHAVE_CONFIG_H','-Wno-address','-Wno-type-limits',
           '-Wno-array-parameter','-Wno-error', '-iprefix',str(sdk/'include')+'/',
           '@'+str(sdk/'flags/includes'),'-I'+str(sdk/'qio_opi/include'),
           '-include',override]
    def compile_one(item):
        p,obj=item;obj.parent.mkdir(parents=True,exist_ok=True)
        try:run(flags+['-c',p,'-o',obj])
        except subprocess.CalledProcessError as e:
            raise RuntimeError(str(p)+'\n'+e.output.decode(errors='replace')) from e
        return obj
    with ThreadPoolExecutor(max_workers=6) as pool:
        objects=list(pool.map(compile_one,selected))
    archive=output/'liblwip.a';archive.unlink(missing_ok=True)
    run([ar,'qc',archive,*objects]);run([ar,'s',archive])
    manifest={'idf':version,'lwip':run(['git','-C',src/'lwip','rev-parse','HEAD']).decode().strip(),
              'tcp_send_buffer_bytes':size,'members':len(objects),
              'sha256':hashlib.sha256(archive.read_bytes()).hexdigest()}
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2))
    print(json.dumps(manifest),flush=True)
    return output


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--idf',required=True);p.add_argument('--packages',default=str(Path.home()/'.platformio/packages'))
    p.add_argument('--output',required=True);p.add_argument('--bytes',type=int,required=True)
    a=p.parse_args();build(a.idf,a.packages,a.output,a.bytes)
