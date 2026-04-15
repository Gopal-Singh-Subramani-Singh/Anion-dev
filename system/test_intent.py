import os
import shutil
import tempfile
import sys

# Ensure system path is added
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))
from anion_exec import ExecutionEngine, validate_path

def test_path_validator():
    assert validate_path("~/Documents/test") == True
    assert validate_path("/tmp/test") == True
    
    # Blocked paths
    assert validate_path("/etc/passwd") == False
    assert validate_path("/usr/bin/python") == False
    assert validate_path("/var/log/syslog") == False
    assert validate_path("/root/secret") == False

class DummyBus:
    def get(self, name):
        class DummySrv:
            def Search(self, q, k, mode): return "[]"
            def GetRecentContexts(self, n, ts): return "[]"
        return DummySrv()

def test_safe_execution_valid():
    engine = ExecutionEngine(bus=DummyBus())
    temp_dir = tempfile.mkdtemp()
    
    # 1. create_dir
    engine._run_tool("fs.create_dir", {"path": os.path.join(temp_dir, "my_new_dir")})
    assert os.path.exists(os.path.join(temp_dir, "my_new_dir"))
    
    # 2. move
    src_file = os.path.join(temp_dir, "test.txt")
    with open(src_file, "w") as f: f.write("test")
    
    dst_file = os.path.join(temp_dir, "my_new_dir", "test.txt")
    engine._run_tool("fs.move", {"src": src_file, "dest": dst_file})
    assert os.path.exists(dst_file)
    assert not os.path.exists(src_file)

    # 3. safe command
    res = engine._run_tool("system.run_safe_command", {"command": "echo hello"})
    assert res == "hello"

    shutil.rmtree(temp_dir)

def test_safe_execution_blocks():
    engine = ExecutionEngine(bus=DummyBus())
    
    try:
        engine._run_tool("fs.create_dir", {"path": "/etc/hack"})
        assert False, "Should have raised an exception!"
    except ValueError as e:
        assert "Unsafe path" in str(e)

    try:
        engine._run_tool("system.run_safe_command", {"command": "echo hack > /etc/passwd"})
        assert False, "Should have raised an exception!"
    except ValueError as e:
        assert "Dangerous character" in str(e)
        
    try:
        engine._run_tool("system.run_safe_command", {"command": "rm -rf ~"})
        assert False, "Should have raised an exception!"
    except ValueError as e:
        assert "is not in the allowlist" in str(e) or "Dangerous character" in str(e)

if __name__ == "__main__":
    test_path_validator()
    test_safe_execution_valid()
    test_safe_execution_blocks()
    print("All tests passed successfully!")
