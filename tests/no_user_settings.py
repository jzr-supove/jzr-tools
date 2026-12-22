"""Import this to keep the developer's own ``config.toml`` out of a test module.

jzr reads its settings from ``JZR_CONFIG_DIR``. From this import on, that is a
folder that does not exist, for the test process and the programs it starts.
"""

import os
import tempfile

os.environ["JZR_CONFIG_DIR"] = os.path.join(tempfile.gettempdir(), "jzr-no-settings-here")
