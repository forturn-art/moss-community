"""Instance-local ZIP decode budget for read-only Office snapshots.

ZIP_STORED/ZIP_DEFLATED are the OPC Office compression methods. Actual inflate
output is limited *inside* zlib, before ZipExtFile truncates to a forged size.
Uses CPython ZipExtFile hooks, covered by the public-reader compatibility tests.
"""
import zipfile
import os
from contextlib import nullcontext
from types import MethodType

MAX_EXPANDED = 64*1024*1024
MAX_ENTRIES = 10000
DECODE_CHUNK = 64*1024


class _Budget:
    def __init__(self, limit):
        self.limit = limit
        self.positions = {}
        self.used = 0

    def remaining(self, name, position):
        # Re-reading a member is not a second expanded copy of the archive.
        return self.limit-self.used+max(0, self.positions.get(name, 0)-position)

    def record(self, name, position):
        old = self.positions.get(name, 0)
        if position > old:
            self.used += position-old
            self.positions[name] = position
        if self.used > self.limit:
            raise ValueError('preview_expanded_limit')


class _Decoder:
    def __init__(self, decoder, name, declared, budget):
        self.decoder, self.name, self.declared, self.budget = decoder, name, declared, budget
        self.produced = 0

    def decompress(self, data, max_length=0):
        limit = min(max_length or DECODE_CHUNK, DECODE_CHUNK,
                    self.declared-self.produced+1,
                    self.budget.remaining(self.name, self.produced)+1)
        result = self.decoder.decompress(data, max(1, limit))
        self.produced += len(result)
        if self.produced > self.declared:
            raise ValueError('preview_expanded_limit')
        self.budget.record(self.name, self.produced)
        return result

    def flush(self):
        # zlib.flush(length) is NOT an output cap. Ended streams have no pending
        # output; never call unbounded flush on truncated or malicious data.
        if not self.decoder.eof:
            raise ValueError('invalid_office_zip_stream')
        return b''

    def __getattr__(self, name):
        return getattr(self.decoder, name)


def _read1(entry, n):
    if entry._compress_type == zipfile.ZIP_STORED:
        result = entry._office_original_read1(n)
        entry._office_budget.record(entry.name, entry._orig_file_size-entry._left)
        return result
    if entry._eof or n <= 0:
        return b''
    # Backward seek resets the decoder; no process-wide ZipFile patch is used.
    if not isinstance(entry._decompressor, _Decoder):
        entry._decompressor = _Decoder(entry._decompressor, entry.name,
                                      entry._orig_file_size, entry._office_budget)
    decoder = entry._decompressor
    n = max(n, entry.MIN_READ_SIZE)

    def decode():
        data = decoder.unconsumed_tail
        if not data:
            data = entry._read2(min(n, DECODE_CHUNK))
        output = decoder.decompress(data, n)
        if not output and not data and not decoder.eof:
            raise ValueError('invalid_office_zip_stream')
        return output

    # max_length can consume all input while retaining internal output. Use the
    # actual decoder EOF, not compressed-input exhaustion, and never flush().
    result = decode()
    while not result and not decoder.eof:
        result = decode()
    entry._left -= len(result)
    if entry._left < 0:
        raise ValueError('preview_expanded_limit')
    if entry._left == 0:
        # Validate the end marker even when the declared length has been reached.
        # An extra decoded byte is rejected inside _Decoder before return.
        while not decoder.eof:
            decode()
    entry._eof = decoder.eof
    if entry._eof and entry._left:
        raise ValueError('invalid_office_zip_stream')
    entry._update_crc(result)
    return result


def check_zip_index(file):
    # CPython's bounded EOCD/ZIP64 reader checks directory size before ZipFile
    # allocates it; the same runtime is already bound for guarded inflation.
    with open(file,'rb') if isinstance(file,(str,bytes,os.PathLike)) else nullcontext(file) as stream:
        position=stream.tell()
        try:record=zipfile._EndRecData(stream)
        finally:stream.seek(position)
    if record is None:raise zipfile.BadZipFile('File is not a zip file')
    if record[zipfile._ECD_ENTRIES_TOTAL]>MAX_ENTRIES or record[zipfile._ECD_SIZE]>8*1024**2:
        raise ValueError('preview_expanded_limit')


class OfficeArchive(zipfile.ZipFile):
    def __init__(self, file, *, expanded_limit=MAX_EXPANDED, check_declared_total=True):
        check_zip_index(file)
        super().__init__(file, 'r')
        try:
            entries = self.infolist()
            if len(entries) > MAX_ENTRIES or (check_declared_total and sum(e.file_size for e in entries) > expanded_limit):
                raise ValueError('preview_expanded_limit')
            if len({e.filename for e in entries}) != len(entries):
                raise ValueError('duplicate_office_zip_member')
            for entry in entries:
                if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise ValueError('unsupported_office_zip_compression')
                if entry.compress_type == zipfile.ZIP_STORED and entry.compress_size != entry.file_size:
                    raise ValueError('preview_expanded_limit')
            self.budget = _Budget(expanded_limit)
        except BaseException:
            self.close()
            raise

    def open(self, name, mode='r', pwd=None, *, force_zip64=False):
        stream = super().open(name, mode, pwd, force_zip64=force_zip64)
        stream._office_budget = self.budget
        stream._office_original_read1 = stream._read1
        stream._read1 = MethodType(_read1, stream)
        return stream
