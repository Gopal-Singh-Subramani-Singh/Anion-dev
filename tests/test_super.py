from anion_terminal1 import AnionShell

shell = AnionShell()
shell._phaseT_enabled = False
print(f"Before: {shell._phaseT_enabled}")

# Simulate user typing :super on
shell.handle_internal(":super on")
print(f"After: {shell._phaseT_enabled}")
