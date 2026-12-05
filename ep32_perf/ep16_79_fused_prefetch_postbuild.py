source_fused_idle('post-build-idle')
assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD^'],text=True).strip()=='a747f90ca69add8f81dcd30cb2a4b0620d8d0c95'
s.update(production_parent='a747f90ca69add8f81dcd30cb2a4b0620d8d0c95',pre_build_idle=True,post_build_idle=True,p04_owned_processes=0,reference_profile_enabled=False,ep16_preready_diagnostic=False)
save()
print(json.dumps({k:v for k,v in s.items() if k!='source_dirty_after'},separators=(',',':')))
