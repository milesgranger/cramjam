import sys

import pytest

from cramjam import File, Buffer, gzip, lz4, snappy, zstd


@pytest.mark.parametrize("Obj", (File, Buffer))
def test_obj_api(tmpdir, Obj):
    if isinstance(Obj, File):
        buf = File(str(tmpdir.join("file.txt")))
    else:
        buf = Buffer()

    assert buf.write(b"bytes") == 5
    assert buf.tell() == 5
    assert buf.seek(0) == 0
    assert buf.read() == b"bytes"
    assert buf.seek(-1, 2) == 4  # set one byte backwards from end; position 4
    assert buf.read() == b"s"
    assert buf.seek(-2, whence=1) == 3  # set two bytes from current (end): position 3
    assert buf.read() == b"es"

    with pytest.raises(ValueError):
        buf.seek(1, 3)  # only 0, 1, 2 are valid seek from positions

    for out in (
        bytearray(b"12345"),
        File(str(tmpdir.join("test.txt"))),
        Buffer(),
    ):
        buf.seek(0)

        expected = b"bytes"

        buf.readinto(out)

        # Will update the output buffer
        if isinstance(out, (File, Buffer)):
            out.seek(0)
            assert out.read() == expected
        else:
            assert out == bytearray(expected)

    # Set the length
    buf.set_len(2)
    buf.seek(0)
    assert buf.read() == b"by"
    buf.set_len(10)
    buf.seek(0)
    assert buf.read() == b"by\x00\x00\x00\x00\x00\x00\x00\x00"

    # truncate
    buf.truncate()
    buf.seek(0)
    assert buf.read() == b""


@pytest.mark.parametrize("Obj", (File, Buffer))
@pytest.mark.parametrize("method", ("write", "readinto"))
def test_self_as_argument_raises_instead_of_panicking(tmpdir, Obj, method):
    buf = File(str(tmpdir.join("file.txt"))) if Obj is File else Buffer()
    buf.write(b"bytes")
    buf.seek(0)

    # Same error as e.g. snappy.compress_into(buf, buf); not a PanicException,
    # which derives from BaseException and escapes `except Exception`
    with pytest.raises(RuntimeError, match="Already borrowed"):
        getattr(buf, method)(buf)

    buf.seek(0)
    assert buf.read() == b"bytes"


@pytest.mark.parametrize("Obj", (File, Buffer))
@pytest.mark.parametrize("out", (b"12345", memoryview(b"12345")))
def test_readinto_rejects_readonly_buffer(tmpdir, Obj, out):
    buf = File(str(tmpdir.join("file.txt"))) if Obj is File else Buffer()
    buf.write(b"bytes")
    buf.seek(0)

    with pytest.raises(OSError, match="read-only"):
        buf.readinto(out)


@pytest.mark.parametrize("Obj", (File, Buffer))
@pytest.mark.parametrize("view", (False, pytest.param(True, marks=pytest.mark.skip_pypy)))
def test_readinto_smaller_output(tmpdir, Obj, view):
    # An output that can't grow is filled, and the rest stays readable, like io.BytesIO and io.FileIO
    buf = File(str(tmpdir.join("file.txt"))) if Obj is File else Buffer()
    buf.write(b"0123456789")
    buf.seek(0)

    chunks = []
    while True:
        out = bytearray(4)
        n = buf.readinto(Buffer(out, copy=False) if view else out)
        if n == 0:
            break
        chunks.append(bytes(out[:n]))
        assert buf.tell() == sum(map(len, chunks))
    assert chunks == [b"0123", b"4567", b"89"]


@pytest.mark.parametrize(
    "op",
    (
        snappy.compress_into,
        snappy.compress_raw_into,
        zstd.compress_into,
        lz4.compress_block_into,
    ),
)
def test_buffer_borrow_held_during_op(op):
    # Input borrow must be held for the whole op (incl. while the GIL is released), so
    # the Buffer can't be resized underneath it; here the output is the same Buffer. #253
    buf = Buffer(b"x" * 1024)
    with pytest.raises(RuntimeError, match="borrowed"):
        op(buf, buf)


@pytest.mark.parametrize("bad", ("text", 123, None))
def test_unsupported_input_raises_type_error(bad):
    with pytest.raises(TypeError, match="expected Buffer, File or a C-contiguous bytes-like object") as info:
        snappy.compress(bad)
    # The real reason is kept in the cause chain.
    assert "bytes-like object is required" in str(info.value.__cause__.__cause__)


@pytest.mark.parametrize("Obj", (File, Buffer))
def test_read_n_bytes_stops_at_end(tmpdir, Obj):
    buf = File(str(tmpdir.join("file.txt"))) if Obj is File else Buffer()
    buf.write(b"bytes")
    buf.seek(0)

    # Like io.BytesIO / io.FileIO: never pad past the end with null bytes
    assert buf.read(100) == b"bytes"
    assert buf.read(100) == b""

    buf.seek(3)
    assert buf.read(10) == b"es"

    # Reading after seeking past the end returns nothing
    buf.seek(10)
    assert buf.read(5) == b""
    buf.seek(10)
    assert buf.read() == b""
    if Obj is Buffer:  # File.read doesn't take a negative size
        buf.seek(10)
        assert buf.read(-1) == b""


def test_buffer_seek_to_negative_position_raises():
    buf = Buffer(b"bytes")
    with pytest.raises(OSError, match="negative position"):
        buf.seek(-1)
    # The position is unchanged and the buffer still works
    assert buf.tell() == 0
    assert buf.write(b"B") == 1
    assert buf.seek(0) == 0
    assert buf.read() == b"Bytes"


def test_buffer_growing_too_far_raises_memory_error():
    # Growing to a size that can't be allocated raises instead of aborting the process
    buf = Buffer(b"bytes")
    buf.seek(sys.maxsize)
    with pytest.raises(MemoryError):
        buf.write(b"x")
    with pytest.raises(MemoryError):
        buf.set_len(sys.maxsize)
    assert buf.seek(0) == 0
    assert buf.read() == b"bytes"


def test_contains_empty():
    # As in Python, empty bytes are part of any bytes; used to raise a PanicException
    for data in (b"", b"bytes"):
        assert b"" in Buffer(data)

        decompressor = gzip.Decompressor()
        decompressor.decompress(gzip.compress(data))
        assert b"" in decompressor
        assert b"nope" not in decompressor
