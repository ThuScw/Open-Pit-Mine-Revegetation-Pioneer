"""Small seekable public HTTP reader for GDAL's Python opener."""
import io,httpx
class HTTPRangeFile(io.RawIOBase):
 def __init__(self,url):
  self.url=url;self.pos=0;self.cache={};self.block=64*1024;self.session=httpx.Client(follow_redirects=True)
  r=self.session.get(url,headers={'Range':'bytes=0-0'},timeout=40)
  r.raise_for_status();self.size=int(r.headers['Content-Range'].split('/')[-1])
 def readable(self):return True
 def seekable(self):return True
 def writable(self):return False
 def tell(self):return self.pos
 def seek(self,offset,whence=0):
  self.pos=offset if whence==0 else self.pos+offset if whence==1 else self.size+offset
  return self.pos
 def read(self,n=-1):
  if n<0:n=self.size-self.pos
  end=min(self.size,self.pos+n);parts=[]
  if n>=self.block:
   start=self.pos
   for attempt in range(3):
    try:
     r=self.session.get(self.url,headers={'Range':f'bytes={start}-{end-1}'},timeout=50)
     b=r.content
     if r.status_code!=206 or r.headers.get('Content-Range','').split('/')[0]!=f'bytes {start}-{end-1}' or len(b)!=end-start:raise IOError('Unexpected HTTP range response')
     self.pos=end;return b
    except Exception:
     if attempt==2:raise
  while self.pos<end:
   k=self.pos//self.block;start=k*self.block
   if k not in self.cache:
    last=min(start+self.block,self.size)-1
    for attempt in range(3):
     try:
      r=self.session.get(self.url,headers={'Range':f'bytes={start}-{last}'},timeout=40)
      b=r.content
      if r.status_code!=206 or r.headers.get('Content-Range','').split('/')[0]!=f'bytes {start}-{last}' or len(b)!=last-start+1:raise IOError('Unexpected HTTP range response')
      self.cache[k]=b
      break
     except Exception:
      if attempt==2:raise
   b=self.cache[k];lo=self.pos-start;hi=min(end-start,len(b));parts.append(b[lo:hi]);self.pos=start+hi
  return b''.join(parts)
 def readinto(self,b):
  v=self.read(len(b));b[:len(v)]=v;return len(v)
 def close(self):
  self.session.close();super().close()
