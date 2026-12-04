import pathlib,re,json
rows=[]
for p in pathlib.Path('.').glob('ep16-341-source*/git.log'):
 t=p.read_text(errors='replace');t=re.sub(r'https://[^/@\s]+:[^/@\s]+@','https://[redacted]@',t)
 rows.append({'directory':str(p.parent),'tail':t[-1100:]})
print(json.dumps({'status':'READ_ONLY_GIT_PREPARATION_LOGS','logs':rows[-2:],'no_npu_launch':True},separators=(',',':')))
