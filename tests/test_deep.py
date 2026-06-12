import time

# Full prompt sequence
start = time.time()

# 1. show_suggestions -> generate() -> build_full_context()
from anion_super_terminal import SuperTerminal

st = SuperTerminal()
t1 = time.time()
suggs = st.get_suggestions()
t2 = time.time()
print(f"get_suggestions: {t2-t1:.2f}s")

# 2. build_prompt -> get_thread_label -> get_active_thread
t3 = time.time()
label = st.get_thread_label()
t4 = time.time()
print(f"get_thread_label: {t4-t3:.2f}s  label={label}")

# 3. build_prompt -> get_cross_device_state
t5 = time.time()
xdev = st.context.get_cross_device_state()
t6 = time.time()
print(f"get_cross_device_state: {t6-t5:.2f}s")

total = time.time() - start
print(f"TOTAL prompt render: {total:.2f}s")
