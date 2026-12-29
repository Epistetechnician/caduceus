import io
import json
import sys

program, inputs, limit = json.load(sys.stdin)
answers = sys.stdout.buffer
sys.stdout = io.StringIO()
space = {"__name__": "skill"}
try:
    exec(compile(program, "skill", "exec"), space)
except BaseException:
    space = {}
results = []
for text in inputs:
    try:
        result = space["run"](text)
        size = len(json.dumps(result, ensure_ascii=False).encode())
        if type(result) is not str or size > limit:
            result = None
    except BaseException:
        result = None
    results.append(result)
answers.write(json.dumps(results, ensure_ascii=False).encode())
answers.flush()
