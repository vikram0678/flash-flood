"""
VIGIL-FLOOD: Causal Temporal Convolutional Network (TCN) Architecture (Step 9)
Implements strictly causal 1D dilated convolutions with residual skip connections.
Output at timestep t depends exclusively on inputs <= t (zero future leakage).
"""

from typing import Sequence
import torch
import torch.nn as nn
import torch.nn.functional as F


class CausalConv1d(nn.Module):
    """1D Convolution with strict left-only padding for temporal causality."""

    def __init__(self, in_channels: int, out_channels: int, kernel_size: int = 3, dilation: int = 1):
        super().__init__()
        self.padding = (kernel_size - 1) * dilation
        self.conv = nn.Conv1d(
            in_channels,
            out_channels,
            kernel_size=kernel_size,
            dilation=dilation,
            padding=0,
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x shape: [B, C, T]
        x_padded = F.pad(x, (self.padding, 0))
        return self.conv(x_padded)


class ChannelLayerNorm1d(nn.Module):
    """Applies LayerNorm strictly across the channel axis at each timestep t (zero temporal leakage)."""

    def __init__(self, num_channels: int):
        super().__init__()
        self.norm = nn.LayerNorm(num_channels)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # [B, C, T] -> [B, T, C] -> LayerNorm(C) -> [B, C, T]
        return self.norm(x.transpose(1, 2)).transpose(1, 2)


class TemporalResidualBlock(nn.Module):
    """Dilated causal residual block with per-timestep ChannelLayerNorm1d and GELU activations."""

    def __init__(
        self,
        in_channels: int,
        out_channels: int,
        kernel_size: int = 3,
        dilation: int = 1,
        dropout: float = 0.2,
    ):
        super().__init__()
        self.conv1 = CausalConv1d(in_channels, out_channels, kernel_size=kernel_size, dilation=dilation)
        self.norm1 = ChannelLayerNorm1d(out_channels)
        self.conv2 = CausalConv1d(out_channels, out_channels, kernel_size=kernel_size, dilation=dilation)
        self.norm2 = ChannelLayerNorm1d(out_channels)
        self.dropout = nn.Dropout(dropout)
        self.downsample = nn.Conv1d(in_channels, out_channels, kernel_size=1) if in_channels != out_channels else None

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out = F.gelu(self.norm1(self.conv1(x)))
        out = self.dropout(out)
        out = F.gelu(self.norm2(self.conv2(out)))
        out = self.dropout(out)
        res = x if self.downsample is None else self.downsample(x)
        return F.gelu(out + res)


class CausalTCN(nn.Module):
    """
    Causal Temporal Convolutional Network for [B, T, F] -> [B, 2] risk prediction.
    With channels=(64, 64, 64) and kernel_size=3, dilations=(1, 2, 4) yield a
    29-step strictly causal receptive field covering full 24h lookbacks.
    """

    def __init__(
        self,
        input_dim: int = 13,
        num_channels: Sequence[int] = (64, 64, 64),
        kernel_size: int = 3,
        dropout: float = 0.2,
        output_dim: int = 2,
    ):
        super().__init__()
        self.input_dim = int(input_dim)
        self.num_channels = list(num_channels)
        self.kernel_size = int(kernel_size)
        self.dropout_rate = float(dropout)
        self.output_dim = int(output_dim)

        self.input_norm = nn.LayerNorm(input_dim)
        blocks = []
        in_ch = input_dim
        for level, out_ch in enumerate(self.num_channels):
            dilation = 2 ** level
            blocks.append(
                TemporalResidualBlock(
                    in_channels=in_ch,
                    out_channels=int(out_ch),
                    kernel_size=self.kernel_size,
                    dilation=dilation,
                    dropout=self.dropout_rate,
                )
            )
            in_ch = int(out_ch)

        self.network = nn.Sequential(*blocks)
        last_ch = self.num_channels[-1]
        self.head = nn.Sequential(
            nn.Linear(last_ch, 32),
            nn.GELU(),
            nn.Dropout(self.dropout_rate),
            nn.Linear(32, output_dim),
            nn.Sigmoid(),
        )

    def forward_sequence(self, x: torch.Tensor) -> torch.Tensor:
        """Returns causal per-timestep hidden features [B, T, C] (useful for causality tests)."""
        x_norm = self.input_norm(x)              # [B, T, F]
        x_t = x_norm.transpose(1, 2)             # [B, F, T]
        feats = self.network(x_t)                # [B, C, T]
        return feats.transpose(1, 2)             # [B, T, C]

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        seq_feats = self.forward_sequence(x)     # [B, T, C]
        last_step = seq_feats[:, -1, :]          # [B, C]
        return self.head(last_step)              # [B, 2]
