import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from space_map_data.utils.files import ParquetFiles, write_parquet

ROWS = pa.table({"id": [1, 2, 3], "name": ["a", None, "c"]})


class TestParquetFiles:
    """Files that grow a table at a time and get their names at the end."""

    def test_the_tables_of_a_file_follow_each_other(self, tmp_path):
        one, other = tmp_path / "x" / "one.parquet", tmp_path / "y" / "other.parquet"
        with ParquetFiles() as files:
            files.write(ROWS, one)
            files.write(ROWS, other, sync=True)
            files.write(ROWS.slice(1), one)
            assert not one.exists()
        assert pq.read_table(one).equals(pa.concat_tables([ROWS, ROWS.slice(1)]))
        write_parquet(ROWS, tmp_path / "whole.parquet")
        assert other.read_bytes() == (tmp_path / "whole.parquet").read_bytes()

    def test_an_error_names_no_file(self, tmp_path):
        with pytest.raises(RuntimeError), ParquetFiles() as files:
            files.write(ROWS, tmp_path / "one.parquet")
            raise RuntimeError
        assert not (tmp_path / "one.parquet").exists()
