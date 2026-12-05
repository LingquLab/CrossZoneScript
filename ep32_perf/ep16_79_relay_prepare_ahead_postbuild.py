assert pathlib.Path(SDK)==FROZEN_SDK and sha(SDK/'deepep-sdk.json')==FROZEN_MANIFEST
assert all(sha(SDK/'lib'/k)==v for k,v in FROZEN_LIBS.items())
installed=pathlib.Path(s['package_selected_by_test']).parent;info=json.loads((installed/'_build_info.json').read_text())
assert info['shmem_runtime']==FROZEN_LIBS and {k:sha(installed/'.libs'/k) for k in FROZEN_LIBS}==FROZEN_LIBS
old_installed=pathlib.Path(frozen_a_build['package_selected_by_test']).parent
headers=lambda base:{str(x.relative_to(base)):sha(x) for x in base.rglob('*') if x.is_file() and x.suffix in ['.h','.hpp','.inc']}
sdk_headers={}
for part in ['include','src']:
 base=SDK/part
 if base.exists():sdk_headers.update({part+'/'+k:v for k,v in headers(base).items()})
assert sdk_headers and headers(installed/'_kernel_src/shmem')==sdk_headers==headers(old_installed/'_kernel_src/shmem')
(R/'frozen-A-sdk-proof.json').write_text(json.dumps(dict(sdk_root=str(SDK),sdk_manifest_sha256=FROZEN_MANIFEST,runtime_hashes=FROZEN_LIBS,jit_header_count=len(sdk_headers),jit_headers=sdk_headers),indent=2))
s.update(original_A_sdk_verified=True,sdk_manifest_sha256=FROZEN_MANIFEST,installed_runtime_matches_A=True,jit_sdk_headers_match_A=True)
source_fused_idle('post-build-idle')
assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD^'],text=True).strip()=='660564922eae609c609b11a92d0fb32a1584a52c'
assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD^^'],text=True).strip()=='b1d6ceb198de86c17b5c174259d6de0755fe3213'
s.update(source_parent='660564922eae609c609b11a92d0fb32a1584a52c',production_parent='b1d6ceb198de86c17b5c174259d6de0755fe3213',pre_build_idle=True,post_build_idle=True,p04_owned_processes=0,reference_profile_enabled=False,ep16_preready_diagnostic=False)
save()
print(json.dumps({k:v for k,v in s.items() if k!='source_dirty_after'},separators=(',',':')))
