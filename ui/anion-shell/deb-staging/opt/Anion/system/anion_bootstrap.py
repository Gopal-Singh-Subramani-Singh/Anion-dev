import os
from pathlib import Path
from system.anion_paths import AnionPaths

class AnionBootstrap:
    def ensure_dirs(self):
        AnionPaths.data_dir()
        AnionPaths.config_dir()
        AnionPaths.cache_dir()
        AnionPaths.runtime_dir()
        AnionPaths.log_dir()
        AnionPaths.db_dir()
        
    def ensure_configs(self):
        pass
        
    def ensure_databases(self):
        pass
        
    def ensure_services(self):
        pass
        
    def ensure_assets(self):
        pass
        
    def run_first_boot(self):
        self.ensure_dirs()
        self.ensure_configs()
        self.ensure_databases()
        self.ensure_services()
        self.ensure_assets()

if __name__ == "__main__":
    bootstrap = AnionBootstrap()
    bootstrap.run_first_boot()
