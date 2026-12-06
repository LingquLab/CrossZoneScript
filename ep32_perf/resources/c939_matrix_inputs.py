"""Independent native input bytes for the frozen seed0 ST, CPU only."""
import struct,hashlib,json
REV='c93976d418b96ab41a710fe754ca38509233dd95'
ROUTES={32:'f659b94843708961e99922d5200b02a18625f28a7bab956baeae5e80edeb9601',64:'59e25b858f16b15922f6205b5d017f1fb7d1b1830b4272f81701b984fa0c1280',128:'5b7eae794d98eaba60e52aa787d05157f6e8964403af768f0f83aa510226767b'}
TABLES={'shared':'2af152d846236c33dd4c17a69057883561139e18b9bf0d1c1f0fc18bb16af64c','expert':'ef68a05cc8e7c703b354d045a7fc152f4e7289a2f169ba37fc06e621ba17f8c7'}
ORDER=[(b,m) for b in [32,64,128] for m in ['mxfp8','shared','expert']]
def fp8(n):
 s=128 if n<0 else 0;n=abs(n)
 if not n:return 0
 e=n.bit_length()-1
 return s|((e+7)<<3)|((n-(1<<e))<<(3-e))
def table(mode):
 return b''.join(struct.pack('<f',(-1 if (c+e)%7==0 else 1)*(0.5+((e*5+c*3)%17)/16)) for e in range(1 if mode=='shared' else 384) for c in range(3584))
def specs(batch,mode):
 d={'indices':('torch.int32',[batch,8]),'input':('torch.float8_e4m3fn' if mode=='mxfp8' else 'torch.bfloat16',[batch,3584]),'weights':('torch.float32',[batch,8])}
 if mode=='mxfp8':d['scales']=('torch.int32',[batch,28])
 else:d['smooth']=('torch.float32',[1 if mode=='shared' else 384,3584])
 return d
def frame(rank,name,data,spec):
 dtype,shape=spec
 meta=json.dumps(dict(rank=rank,tensor=name,shape=shape,dtype=dtype,byte_order='little'),sort_keys=True,separators=(',',':')).encode()
 return struct.pack('<Q',len(meta))+meta+struct.pack('<Q',len(data))+data
def expected(rank,batch,mode,routes):
 assert (batch,mode) in ORDER
 route_hash=hashlib.sha256(json.dumps(routes,separators=(',',':')).encode()).hexdigest();assert route_hash==ROUTES[batch]
 codes={n:bytes([fp8(n)]) if mode=='mxfp8' else struct.pack('<f',float(n))[2:] for n in range(-8,16)}
 rows=[]
 for t in range(batch):
  values=[(rank*3+t*5+c)%17-8 for c in range(3584)];values[:4]=[rank//16,rank%16,t//16,t%16];rows.append(b''.join(codes[n] for n in values))
 d={'input':b''.join(rows),'indices':struct.pack('<'+'i'*(batch*8),*(e for row in routes[rank] for e in row)),'weights':struct.pack('<8f',*(n/32 for n in range(1,9)))*batch}
 if mode=='mxfp8':d['scales']=bytes.fromhex('7f7f7f7f')*(batch*28)
 else:
  d['smooth']=table(mode);assert hashlib.sha256(d['smooth']).hexdigest()==TABLES[mode]
 return d
