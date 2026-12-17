# CNN Baseline Offline Model (`models/cnn_baseline/`)

To run both the **in-browser TensorFlow.js CNN toggle** and **`evaluate.py`** offline without fetching from GitHub at runtime, download the TensorFlow.js model artifacts from `rexsimiloluwah/PLANT-DISEASE-CLASSIFIER-WEB-APP-TENSORFLOWJS` into this folder.

## 1. Download Commands (Run on Your Machine)

From the project root (`kisan-alert-main/`):

### Windows (PowerShell)
```powershell
New-Item -ItemType Directory -Force -Path models\cnn_baseline | Out-Null
$base = "https://raw.githubusercontent.com/rexsimiloluwah/PLANT-DISEASE-CLASSIFIER-WEB-APP-TENSORFLOWJS/master/tensorflowjs-model"
Invoke-WebRequest "$base/model.json" -OutFile "models\cnn_baseline\model.json"
$manifest = (Get-Content "models\cnn_baseline\model.json" | ConvertFrom-Json).weightsManifest
foreach ($group in $manifest) {
  foreach ($path in $group.paths) {
    Invoke-WebRequest "$base/$path" -OutFile "models\cnn_baseline\$path"
  }
}
```

### Linux / macOS / Colab (Bash)
```bash
mkdir -p models/cnn_baseline
BASE="https://raw.githubusercontent.com/rexsimiloluwah/PLANT-DISEASE-CLASSIFIER-WEB-APP-TENSORFLOWJS/master/tensorflowjs-model"
curl -fsSL "$BASE/model.json" -o models/cnn_baseline/model.json
python3 -c 'import json, urllib.request; m=json.load(open("models/cnn_baseline/model.json"))["weightsManifest"]; [urllib.request.urlretrieve(f"'"$BASE"'/{p}", f"models/cnn_baseline/{p}") for g in m for p in g["paths"]]'
```

## 2. How to Verify the CNN Class Order

`model.json` stores Keras MobileNetV2 layer weights (`38` output logits), not string class names. After downloading, verify that output indices match `api/disease_catalog.json`:

1. Inspect the source repo's frontend class list / notebook label array to confirm exact 38-class order against `models/cnn_baseline/class_names.json`.
2. Run a sanity check with `tensorflowjs` on known sample images (e.g. `Potato___Late_blight` = index `21`, `Tomato___healthy` = index `37`, `Apple___Apple_scab` = index `0`):
```bash
python -c "
import tensorflowjs as tfjs, numpy as np
from PIL import Image
model = tfjs.converters.load_keras_model('models/cnn_baseline/model.json')
img = Image.open('datasets/PlantVillage/Potato___Late_blight/<sample>.jpg').convert('RGB').resize((224,224))
x = np.expand_dims((np.asarray(img, dtype=np.float32) - 127.5) / 127.5, 0)
print('Predicted idx:', int(np.argmax(model.predict(x, verbose=0)[0])), '(expected 21 for Potato Late Blight)')
"
```
3. To evaluate offline in `evaluate.py`, either pass `--cnn_tfjs models/cnn_baseline/model.json` (requires `tensorflowjs` + `tensorflow`) or convert to Keras `.h5`:
```bash
tensorflowjs_converter --input_format=tfjs_layers_model --output_format=keras models/cnn_baseline/model.json models/cnn_baseline/cnn_baseline.h5
```
