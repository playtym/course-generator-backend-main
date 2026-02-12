# Test 2: CNNs - How Convolution Works

**Generated:** 2026-02-10 11:43:04

---

## How Convolution Works

Imagine you're trying to find all the vertical edges in an image. You could scan across the image with a small window that's specifically designed to detect vertical lines. As you slide this window left to right, top to bottom, you multiply the pixel values in the window with your edge-detection pattern, add them up, and record the result. That's convolution—and it's the core operation that makes CNNs powerful for image tasks.

### The Convolution Operation Explained

Convolution is essentially a learnable pattern detector. Instead of manually designing edge detectors, a CNN learns what patterns to look for. Here's what happens:

You start with an **input image** (let's say 28×28 pixels). You then define a small **filter** (also called a kernel)—typically 3×3 or 5×5 pixels. This filter contains weights that the network will learn during training. You place this filter at the top-left corner of your image, multiply each pixel value by the corresponding filter weight, sum all these products, and write the result to a new location. Then you slide the filter one pixel to the right and repeat. When you reach the right edge, you move down one row and start over from the left.

```mermaid
graph TD
    A["5×5 Input Image<br/>with 3×3 Filter"] --> B["Position 1<br/>Top-Left Corner"]
    B --> C["Multiply & Sum<br/>Elements"]
    C --> D["Output: 4"]
    D --> E["Feature Map<br/>Position 1,1"]
    
    E --> F["Position 2<br/>Slide Right"]
    F --> G["Multiply & Sum<br/>Elements"]
    G --> H["Output: 7"]
    H --> I["Feature Map<br/>Position 1,2"]
    
    I --> J["Position 3<br/>Slide Down"]
    J --> K["Multiply & Sum<br/>Elements"]
    K --> L["Output: 5"]
    L --> M["Feature Map<br/>Position 2,1"]
    
    M --> N["Position 4<br/>Bottom-Right"]
    N --> O["Multiply & Sum<br/>Elements"]
    O --> P["Output: 6"]
    P --> Q["Feature Map<br/>Position 3,3"]
    
    Q --> R["3×3 Feature Map<br/>Complete"]
    
    style A fill:#e1f5ff
    style R fill:#c8e6c9
    style D fill:#fff9c4
    style H fill:#fff9c4
    style L fill:#fff9c4
    style P fill:#fff9c4
```

As shown above, what emerges is a new, smaller image called a **feature map**. If your original image was 28×28 and you used a 3×3 filter with a stride of 1 (moving one pixel at a time), your feature map would be 26×26. Each value in this feature map represents how much that region of the image "matches" the pattern in your filter.

### Why Convolution Works for Images

Convolution has two superpowers for image processing:

**Parameter sharing**: The same filter slides across the entire image. This means you're using far fewer weights than a fully connected layer would require. A fully connected layer connecting a 28×28 image to a 26×26 output would need millions of parameters. Convolution with one 3×3 filter needs only 9 weights (plus a bias). This makes the network efficient and prevents overfitting.

**Local connectivity**: Filters only look at small regions at a time. This respects the structure of images—nearby pixels are more related to each other than distant ones. A pixel's color is heavily influenced by its neighbors, not by pixels on the opposite side of the image. Convolution captures this locality naturally.

### From One Filter to Many

A single filter detects one type of pattern (like vertical edges). Real images are complex, so we use **multiple filters**. A typical CNN layer might have 32 or 64 filters, each learning to detect different features. When you apply all these filters to one input image, you get 32 or 64 feature maps stacked together. This creates a 3D output: height × width × number_of_filters.

![Multi-layer feature extraction showing how multiple filters create feature maps and how they stack - Show an input image, then 3-4 different filters each detecting different features (edges, corners, textures), resulting feature maps for each filter, and then how these stack into a 3D tensor. Include a second convolutional layer to show how deeper layers build on earlier features.](https://res.cloudinary.com/dzsb7nxnm/image/upload/v1770703944/course_visuals/ai_generated/course_visuals/ai_generated/Multi_layer_feature_extraction_showing_how_multipl_20260210_061222.jpg)

Early layers learn simple features (edges, corners, textures). Deeper layers combine these simple features into more complex patterns (eyes, wheels, fur). By the time you reach the classification layer, the network has built up a rich representation of what's in the image.

### Convolution in Practice

Here's how convolution looks in code using PyTorch:

```python
import torch
import torch.nn as nn

# Create a simple convolutional layer
# Input: 1 channel (grayscale), Output: 32 channels
# Kernel size: 3x3
conv_layer = nn.Conv2d(in_channels=1, out_channels=32, kernel_size=3)

# Create a sample image (batch_size=1, channels=1, height=28, width=28)
image = torch.randn(1, 1, 28, 28)

# Apply convolution
feature_maps = conv_layer(image)
print(feature_maps.shape)  # Output: torch.Size([1, 32, 26, 26])
```

Notice the output shape: 26×26 instead of 28×28. This shrinking happens because the filter can't extend beyond the image boundaries. If you want to maintain the same size, you can add **padding**—extra rows and columns of zeros around the image edges:

```python
# Conv2d with padding=1 keeps the same spatial dimensions
conv_layer = nn.Conv2d(in_channels=1, out_channels=32, kernel_size=3, padding=1)
feature_maps = conv_layer(image)
print(feature_maps.shape)  # Output: torch.Size([1, 32, 28, 28])
```

You can also increase the **stride**—how many pixels you jump with each filter placement. A stride of 2 means you move the filter 2 pixels at a time, which downsamples the feature map:

```python
# Conv2d with stride=2 reduces spatial dimensions by half
conv_layer = nn.Conv2d(in_channels=1, out_channels=32, kernel_size=3, stride=2, padding=1)
feature_maps = conv_layer(image)
print(feature_maps.shape)  # Output: torch.Size([1, 32, 14, 14])
```

### Putting It Together

Convolution is deceptively simple—it's just sliding a small window across an image and recording pattern matches. But this simplicity is its strength. By stacking multiple convolutional layers, each learning richer features from the layer before, you build a powerful image classifier. The network doesn't need to see every possible image to recognize patterns; it learns that certain local features matter, and it detects those features efficiently wherever they appear in an image.

---

**Metadata:**
- Visual count: 2/2
- Search count: 0/1
- Content length: 6520 characters
