from ultralytics import YOLO
import torch
from torch.export import export
from executorch.exir import to_edge_transform_and_lower
from executorch.backends.xnnpack.partition.xnnpack_partitioner import XnnpackPartitioner
from executorch.exir.backend.backend_api import to_backend

# Load YOLO model
# Use 'yolov8n.pt' for YOLOv8 OR 'yolo26n.pt' for YOLOv26
yolo = YOLO('yolo26n.pt')  # Recommended: YOLOv26 for better performance
pytorch_model = yolo.model
pytorch_model.eval()

# Export to ExecuTorch
example_input = torch.randn(1, 3, 640, 640)
exported_program = export(pytorch_model, (example_input,))
edge_program = exported_program.to_backend(XnnpackPartitioner())
et_program = edge_program.to_executorch()

# Save as .pte file
with open("yolo_detector.pte", "wb") as f:
    f.write(et_program.buffer)
print("YOLO model converted to yolo_detector.pte")
