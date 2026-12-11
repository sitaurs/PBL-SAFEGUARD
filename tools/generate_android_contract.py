#!/usr/bin/env python3
"""Generate response shapes and test fixtures from the supplied OpenAPI, without credentials for runtime."""
import argparse
import json
from pathlib import Path
import yaml
ROOT=Path(__file__).resolve().parent.parent
def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('android_project',type=Path);args=parser.parse_args()
    contract_path=ROOT/'docs/api/openapi.yaml'
    contract=yaml.safe_load(contract_path.read_text())
    keys={'$ref','type','properties','required','enum','anyOf','minimum','maximum','format','pattern','minLength','maxLength','minItems','maxItems','items'}
    def shape(value):
        if isinstance(value,list):return [shape(x) for x in value]
        if not isinstance(value,dict):return value
        out={}
        for key,value in value.items():
            if key not in keys:continue
            out[key]={k:shape(v) for k,v in value.items()} if key=='properties' else shape(value)
        return out
    schemas={name:shape(value) for name,value in contract['components']['schemas'].items()}
    operations=[]
    for path,methods in contract['paths'].items():
        if not path.startswith('/api/v1/'):continue
        for method,op in methods.items():
            if method not in ['get','post','patch','put','delete']:continue
            for status,response in op['responses'].items():
                if status.startswith('2'):
                    ref=response.get('content',{}).get('application/json',{}).get('schema',{}).get('$ref')
                    if ref:operations.append([method.upper(),path,ref.rsplit('/',1)[-1]])
    payload=json.dumps({'schemas':schemas,'operations':operations},separators=(',',':'))
    if len(payload.encode())>60000:raise ValueError('split generated constant before exceeding class-file limit')
    out=args.android_project/'app/src/main/java/com/example/monitoringsafeguard/api/ContractShapes.java'
    out.write_text('package com.example.monitoringsafeguard.api;\n// Generated from docs/api/openapi.yaml; do not hand-edit.\n'
                   'final class ContractShapes { static final String JSON = '+json.dumps(payload)+'; }\n')
    out=args.android_project/'app/src/test/resources/backend_examples.json';out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps({k:v.get('example') for k,v in contract['components']['schemas'].items()},default=str))
    print('Generated contract shapes:',len(payload.encode()),'bytes')
if __name__=='__main__':main()
