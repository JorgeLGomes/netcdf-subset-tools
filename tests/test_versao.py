"""--version nos dois comandos."""
import pytest

from netcdf_subset_tools import __version__, converter, subset


@pytest.mark.parametrize("main", [subset.main, converter.main])
def test_version(main, capsys):
    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0
    assert capsys.readouterr().out.strip().endswith(" " + __version__)
