source_fused_idle('post-build-idle')
assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD^'],text=True).strip()=='586caf8b9489ecf016ad2ac47fca6abad120d7a4'
s.update(production_parent='586caf8b9489ecf016ad2ac47fca6abad120d7a4',pre_build_idle=True,post_build_idle=True,p04_owned_processes=0,reference_profile_enabled=False,ep16_preready_diagnostic=False)
save()
print(json.dumps({k:v for k,v in s.items() if k!='source_dirty_after'},separators=(',',':')))
