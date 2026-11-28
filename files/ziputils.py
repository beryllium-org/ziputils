from binascii import crc32
from struct import unpack_from
from io import BytesIO
import zlib

try:
    import deflate

    _streaming = True
except ImportError:
    deflate = None
    _streaming = False

_SIG_EOCD = b"PK\x05\x06"
_SIG_LOCAL = b"PK\x03\x04"
_SIG_DESC = b"PK\x07\x08"
_CHUNK = 512


def _decode_name(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeError:
        return raw.decode("latin-1")


def _encode_name(name):
    try:
        return name.encode("utf-8")
    except UnicodeError:
        return name.encode("latin-1")


def open_read(path, resolver=None):
    # resolve() mangles foreign-mount paths (it prefixes the virtual root
    # onto anything absolute); fall back to the raw path on failure
    if resolver is not None:
        try:
            return open(resolver(path), "rb")
        except OSError:
            pass
    return open(path, "rb")


class ZipEntry:
    def __init__(self, name, flags, method, crc, csize, usize, offset):
        self.name = name
        self.flags = flags
        self.method = method
        self.crc = crc
        self.compress_size = csize
        self.uncompress_size = usize
        self.header_offset = offset

    @property
    def is_dir(self):
        return self.name.endswith("/")

    def __repr__(self):
        return f"<ZipEntry {self.name} {self.uncompress_size}>"


class _EntryStream:
    # File-like over one archive member. The streaming deflate path never
    # holds more than one chunk; the fallback buffers one entry whole.
    def __init__(self, reader, entry):
        if entry.flags & 1:
            raise ValueError("Encrypted entries are not supported")
        self._entry = entry
        self._f = reader._f
        self._f.seek(entry.header_offset)
        if self._f.read(4) != _SIG_LOCAL:
            raise ValueError("Bad local header")
        _, lflags, lmethod, _, _, _, _, _, nlen, elen = unpack_from(
            "<HHHHHIIIHH", self._f.read(26)
        )
        self._f.seek(nlen + elen, 1)
        self._method = entry.method
        self._left = entry.uncompress_size
        self._crc = 0
        self._decomp = None
        self._buf = b""
        self._pos = 0
        if self._method == 8:
            if _streaming:
                self._decomp = deflate.DeflateIO(self._f, deflate.RAW, 15)
            else:
                try:
                    self._buf = zlib.decompress(self._f.read(entry.compress_size), -15)
                except zlib.error:
                    raise ValueError("Corrupt entry")
        elif self._method != 0:
            raise ValueError("Unsupported compression method " + str(self._method))

    def read(self, n=-1):
        if self._left == 0:
            return b""
        if n is None or n < 0 or n > self._left:
            n = self._left
        if self._method == 0:
            data = self._f.read(n)
        elif self._decomp is not None:
            data = self._decomp.read(n)
        else:
            data = self._buf[self._pos : self._pos + n]
            self._pos += n
        if not data:
            if self._left:
                raise ValueError("Truncated entry")
            return b""
        self._crc = crc32(data, self._crc)
        self._left -= len(data)
        if self._left == 0:
            if self._crc != self._entry.crc:
                raise ValueError("CRC mismatch")
        return data

    def close(self):
        if self._decomp is not None:
            self._decomp.close()
            self._decomp = None
        if self._left:
            raise ValueError("Truncated entry")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class ZipReader:
    def __init__(self, path, resolver=None):
        self._f = open_read(path, resolver)
        self._f.seek(0, 2)
        size = self._f.tell()
        self._entries = []
        self._parse_end(size)
        self._parse_central()

    def _parse_end(self, size):
        window = 1024
        while True:
            base = max(0, size - window)
            self._f.seek(base)
            tail = self._f.read(size - base)
            pos = tail.rfind(_SIG_EOCD)
            if pos != -1 and pos + 22 <= len(tail):
                end = base + pos
                self._f.seek(end)
                clen = unpack_from("<H", tail, pos + 20)[0]
                eocd = self._f.read(min(22 + clen, size - end))
                _, _, _, total, cdsize, cdoff, _ = unpack_from("<HHHHIIH", eocd, 4)
                if cdoff > size or total > 65534:
                    raise ValueError("ZIP64 archives are not supported")
                self._cdsize = cdsize
                self._cdoff = cdoff
                self._count = total
                return
            if window >= 66000 or base == 0:
                raise ValueError("End of central directory not found")
            window *= 2

    def _parse_central(self):
        self._f.seek(self._cdoff)
        raw = self._f.read(self._cdsize)
        pos = 0
        for _ in range(self._count):
            if raw[pos : pos + 4] != b"PK\x01\x02":
                raise ValueError("Bad central directory")
            (
                _,  # version made
                _,  # version needed
                flags,
                method,
                _,  # time
                _,  # date
                crc,
                csize,
                usize,
                nlen,
                elen,
                clen,
                _,  # disk start
                _,  # internal attrs
                _,  # external attrs
                offset,
            ) = unpack_from("<HHHHHHIIIHHHHHII", raw[pos + 4 : pos + 46])
            self._entries.append(
                ZipEntry(
                    _decode_name(raw[pos + 46 : pos + 46 + nlen]),
                    flags,
                    method,
                    crc,
                    csize,
                    usize,
                    offset,
                )
            )
            pos += 46 + nlen + elen + clen
        del raw
        self._f.seek(0)

    def infolist(self):
        return list(self._entries)

    def names(self):
        return [i.name for i in self._entries]

    def info(self, name):
        for i in self._entries:
            if i.name == name:
                return i
        raise KeyError(name)

    def open(self, name):
        entry = self.info(name)
        if entry.is_dir:
            raise ValueError("Not a file")
        return _EntryStream(self, entry)

    def stream(self, name, chunk=_CHUNK):
        with self.open(name) as es:
            while True:
                data = es.read(chunk)
                if not data:
                    return
                yield data

    def read(self, name):
        res = b""
        for data in self.stream(name):
            res += data
        return res

    def extract(self, name, dest):
        with open(dest, "wb") as f:
            total = 0
            for data in self.stream(name):
                f.write(data)
                total += len(data)
            f.flush()
        return total

    def test(self, name=None):
        targets = self._entries if name is None else [self.info(name)]
        for i in targets:
            if not i.is_dir:
                self.read(i.name)
        return True

    def close(self):
        self._f.close()


class _Counter:
    # Python-object stream for DeflateIO; counts compressed bytes because
    # write-mode tell() is unreliable on CircuitPython VFS
    def __init__(self, f, writer):
        self._f = f
        self._writer = writer
        self.n = 0

    def write(self, data):
        self._f.write(data)
        self._writer._off += len(data)
        self.n += len(data)

    def flush(self):
        self._f.flush()


class ZipWriter:
    # Streaming zip writer: local headers with data descriptors, so files
    # are never buffered whole. deflate when available, store otherwise.
    # All offsets are counted, never told.
    def __init__(self, fileobj, use_deflate=None):
        self._f = fileobj
        self._index = []
        # use_deflate=False forces store mode regardless of module presence
        self._deflate = _streaming if use_deflate is None else use_deflate
        self._off = 0

    def _w(self, data):
        self._f.write(data)
        self._off += len(data)

    def add(self, src, name=None, resolver=None):
        if name is None:
            name = src[src.rfind("/") + 1 :]
        with open_read(src, resolver) as f:
            self._add_stream(f, name)

    def add_bytes(self, name, data):
        self._add_stream(BytesIO(data), name)

    def _add_stream(self, f, name):
        raw = _encode_name(name)
        flags = 0
        if any(b > 127 for b in raw):
            flags |= 0x800
        offset = self._off
        method = 8 if self._deflate else 0
        self._w(_SIG_LOCAL)
        self._w(
            b"\x14\x00"
            + flags.to_bytes(2, "little")
            + method.to_bytes(2, "little")
            + (0).to_bytes(16, "little")
            + len(raw).to_bytes(2, "little")
            + (0).to_bytes(2, "little")
        )
        self._w(raw)
        crc = 0
        usize = 0
        if method == 8:
            cnt = _Counter(self._f, self)
            decomp = deflate.DeflateIO(cnt, deflate.RAW, 15)
            while True:
                data = f.read(_CHUNK)
                if not data:
                    break
                decomp.write(data)
                crc = crc32(data, crc)
                usize += len(data)
            decomp.close()
            self._f.flush()
            csize = cnt.n
            del cnt, decomp
        else:
            while True:
                data = f.read(_CHUNK)
                if not data:
                    break
                self._w(data)
                crc = crc32(data, crc)
                usize += len(data)
            csize = usize
        self._w(_SIG_DESC)
        self._w(
            crc.to_bytes(4, "little")
            + csize.to_bytes(4, "little")
            + usize.to_bytes(4, "little")
        )
        self._index.append((name, method, crc, csize, usize, offset, flags))

    def close(self):
        cdoff = self._off
        for name, method, crc, csize, usize, offset, flags in self._index:
            raw = _encode_name(name)
            self._w(b"PK\x01\x02")
            self._w(
                b"\x14\x00\x14\x00"
                + flags.to_bytes(2, "little")
                + method.to_bytes(2, "little")
                + (0).to_bytes(4, "little")
                + crc.to_bytes(4, "little")
                + csize.to_bytes(4, "little")
                + usize.to_bytes(4, "little")
                + len(raw).to_bytes(2, "little")
                + (0).to_bytes(2, "little")
                + (0).to_bytes(2, "little")
                + (0).to_bytes(2, "little")
                + (0).to_bytes(2, "little")
                + (0).to_bytes(4, "little")
                + offset.to_bytes(4, "little")
            )
            self._w(raw)
        cdsize = self._off - cdoff
        if len(self._index) > 65534:
            raise ValueError("Too many entries for a plain zip")
        self._w(_SIG_EOCD)
        self._w(
            (0).to_bytes(2, "little")
            + (0).to_bytes(2, "little")
            + len(self._index).to_bytes(2, "little")
            + len(self._index).to_bytes(2, "little")
            + cdsize.to_bytes(4, "little")
            + cdoff.to_bytes(4, "little")
            + (0).to_bytes(2, "little")
        )
        self._f.flush()
