import os
import sys

sys.path.insert(0, os.path.join(os.getcwd(), 'system'))
from model_hub import ModelHub

hub = ModelHub()
print("Roles:", hub.get_roles_with_providers())
