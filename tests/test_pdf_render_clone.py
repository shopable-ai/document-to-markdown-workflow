import ctypes
import errno

import pytest

from adapters import pdf_render_clone


def test_render_clone_is_exclusive_and_mutation_isolated(tmp_path):
    source, destination = tmp_path / "source.png", tmp_path / "copy.png"
    source.write_bytes(b"generated page")
    if not pdf_render_clone.try_clone_render(source, destination):
        pytest.skip("this volume does not support cloning")
    assert destination.read_bytes() == source.read_bytes()
    assert destination.stat().st_nlink == 1 and not destination.samefile(source)
    with pytest.raises(FileExistsError):
        pdf_render_clone.try_clone_render(source, destination)
    destination.write_bytes(b"edited reader asset")
    assert source.read_bytes() == b"generated page"


@pytest.mark.parametrize("error", [errno.EXDEV, errno.ENOTSUP, errno.ENOSPC])
def test_only_unsupported_clone_errors_allow_copy_fallback(tmp_path, monkeypatch, error):
    source, destination = tmp_path / "source.png", tmp_path / "copy.png"
    source.write_bytes(b"generated page")

    def fail(*_args):
        ctypes.set_errno(error)
        return -1

    monkeypatch.setattr(pdf_render_clone, "_clone_function", lambda: fail)
    if error == errno.ENOSPC:
        with pytest.raises(OSError) as raised:
            pdf_render_clone.try_clone_render(source, destination)
        assert raised.value.errno == error
    else:
        assert pdf_render_clone.try_clone_render(source, destination) is False
    assert not destination.exists()
