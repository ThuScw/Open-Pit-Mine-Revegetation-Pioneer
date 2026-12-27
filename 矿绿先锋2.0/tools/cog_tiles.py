"""Batch-only classic COG reader. No Python network callbacks under GDAL locks."""
import math
import threading
from http.client import HTTPSConnection, HTTPException
from struct import unpack_from, pack_into
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import getproxies, Request
from contextlib import contextmanager

import rasterio
from rasterio.io import MemoryFile
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds
from tools.catalogue import TLS, sat


class Pool(threading.local):
    def __init__(self):
        self.sessions = {}
        self.proxy = urlsplit(getproxies().get('https',''))

    def open(self, request, timeout=70):
        if isinstance(request,str):
            request = Request(request)
        url = urlsplit(request.full_url)
        host = url.hostname
        for i in range(2):
            conn = self.sessions.get(host)
            if not conn:
                if self.proxy.hostname:
                    conn = HTTPSConnection(self.proxy.hostname, self.proxy.port, timeout=70, context=TLS)
                    conn.set_tunnel(host,443)
                else:
                    conn = HTTPSConnection(host,timeout=70,context=TLS)
                self.sessions[host] = conn
            try:
                conn.request('GET', request.selector, headers=dict(request.header_items()))
                response = conn.getresponse()
                if response.status >= 300:
                    self.sessions.pop(host)
                    raise HTTPError(url.path,response.status,response.reason,response.headers,response)
                return response
            except (HTTPException, OSError) as exc:
                self.sessions.pop(host,conn).close()
                if i or isinstance(exc,HTTPError):
                    raise


class Tiles(sat._RangeFile):
    block_size = 32768

    @contextmanager
    def dataset(self, bounds, native):
        # Keep the metadata intact, relocating just the intersecting blocks of IFD0.
        buf = bytearray(self.cache[0])
        if buf[:4] != b'II*\x00':
            raise ValueError('Expected little-endian classic GeoTIFF')
        pos = unpack_from('<I',buf,4)[0]
        tags = {}
        for i in range(unpack_from('<H',buf,pos)[0]):
            tag, typ, n, ptr = unpack_from('<HHII',buf,pos+2+i*12)
            tags[tag] = (typ,n,ptr)
        typ, count, start = tags[324]
        typ2, count2, lengths = tags[325]
        if typ!=4 or typ2!=4 or count!=count2 or count<=1:
            raise ValueError('Unexpected COG tile index')
        needed = max(start,lengths) + count*4
        if len(buf)<needed:
            buf.extend(self._fetch(len(buf),needed-1))
        with MemoryFile(bytes(buf)) as tmp, tmp.open() as ds:
            if ds.count!=1 or not ds.crs or not ds.crs.is_projected:
                raise ValueError('Unexpected COG grid')
            pad = max(native,20)
            x,y,x1,y1 = transform_bounds('EPSG:4326',ds.crs,*bounds,densify_pts=21)
            w = from_bounds(x-pad,y-pad,x1+pad,y1+pad,ds.transform)
            h,b = ds.block_shapes[0]
            nb = math.ceil(ds.width/b)
            if nb*math.ceil(ds.height/h)!=count:
                raise ValueError('Invalid COG index')
            tiles = [i*nb+j for i in range(max(0,int(w.row_off//h)),min(math.ceil(ds.height/h),math.ceil((w.row_off+w.height)/h)))
                     for j in range(max(0,int(w.col_off//b)),min(nb,math.ceil((w.col_off+w.width)/b)))]
        spans = []
        for i in tiles:
            offset = unpack_from('<I',buf,start+i*4)[0]
            size = unpack_from('<I',buf,lengths+i*4)[0]
            if not size:
                continue
            if not spans or offset-spans[-1][1]>64 or offset<spans[-1][1]:
                spans.append([offset,offset+size,[]])
            spans[-1][1] = offset+size
            spans[-1][2].append((i,offset))
        for left,right,members in spans:
            for i,offset in members:
                pack_into('<I',buf,start+i*4,len(buf)+offset-left)
            buf.extend(self._fetch(left,right-1))
        with MemoryFile(bytes(buf)) as mem, mem.open() as ds:
            yield ds
