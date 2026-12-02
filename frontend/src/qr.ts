/** 零依赖纯 TypeScript ISO/IEC 18004 QR Code 编码器（Byte 模式，Version 1–6，ECC Level M）。
 *
 * 用于局域网设备配对时在本机浏览器离网直接渲染标准 SVG 二维码，零外部 CDN 依赖。
 */

const GF_EXP = new Uint8Array(512);
const GF_LOG = new Uint8Array(256);

(() => {
  let x = 1;
  for (let i = 0; i < 255; i += 1) {
    GF_EXP[i] = x;
    GF_LOG[x] = i;
    x <<= 1;
    if (x & 0x100) x ^= 0x11d;
  }
  for (let i = 255; i < 512; i += 1) {
    GF_EXP[i] = GF_EXP[i - 255];
  }
})();

function gfMul(a: number, b: number): number {
  if (a === 0 || b === 0) return 0;
  return GF_EXP[GF_LOG[a] + GF_LOG[b]];
}

function rsGeneratorPoly(degree: number): number[] {
  let poly = [1];
  for (let i = 0; i < degree; i += 1) {
    const next = new Array<number>(poly.length + 1).fill(0);
    const factor = GF_EXP[i];
    for (let j = 0; j < poly.length; j += 1) {
      next[j] ^= poly[j];
      next[j + 1] ^= gfMul(poly[j], factor);
    }
    poly = next;
  }
  return poly;
}

function rsRemainder(data: number[], ecLen: number): number[] {
  const gen = rsGeneratorPoly(ecLen);
  const res = new Array<number>(ecLen).fill(0);
  for (const byte of data) {
    const factor = byte ^ res[0];
    res.shift();
    res.push(0);
    if (factor !== 0) {
      for (let i = 0; i < ecLen; i += 1) {
        res[i] ^= gfMul(gen[i + 1], factor);
      }
    }
  }
  return res;
}

type VersionSpec = {
  version: number;
  size: number;
  dataCodewords: number;
  ecPerBlock: number;
  blocks: number;
  alignments: number[];
};

// ECC Level M 容量表（Version 1..6，最高支持 106 字节 UTF-8 URL）
const VERSION_SPECS: VersionSpec[] = [
  { version: 1, size: 21, dataCodewords: 16, ecPerBlock: 10, blocks: 1, alignments: [] },
  { version: 2, size: 25, dataCodewords: 28, ecPerBlock: 16, blocks: 1, alignments: [6, 18] },
  { version: 3, size: 29, dataCodewords: 44, ecPerBlock: 26, blocks: 1, alignments: [6, 22] },
  { version: 4, size: 33, dataCodewords: 64, ecPerBlock: 18, blocks: 2, alignments: [6, 26] },
  { version: 5, size: 37, dataCodewords: 86, ecPerBlock: 24, blocks: 2, alignments: [6, 30] },
  { version: 6, size: 41, dataCodewords: 108, ecPerBlock: 16, blocks: 4, alignments: [6, 34] },
];

// ECC Level M（格式位 00）对应 8 种掩码的 15 位预计算 BCH(15,5) 掩码格式值
const FORMAT_BITS_M = [
  0x5412, 0x5125, 0x5e7c, 0x5b4b, 0x45f9, 0x40ce, 0x4f97, 0x4aa0,
];

function placeFinder(
  modules: (boolean | null)[][],
  isFunc: boolean[][],
  row: number,
  col: number,
) {
  const size = modules.length;
  for (let dr = -1; dr <= 7; dr += 1) {
    for (let dc = -1; dc <= 7; dc += 1) {
      const r = row + dr;
      const c = col + dc;
      if (r < 0 || r >= size || c < 0 || c >= size) continue;
      const onBorder =
        dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6 && (dr === 0 || dr === 6 || dc === 0 || dc === 6);
      const inCenter = dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4;
      modules[r][c] = onBorder || inCenter;
      isFunc[r][c] = true;
    }
  }
}

function placeAlignment(
  modules: (boolean | null)[][],
  isFunc: boolean[][],
  centerR: number,
  centerC: number,
) {
  for (let dr = -2; dr <= 2; dr += 1) {
    for (let dc = -2; dc <= 2; dc += 1) {
      const r = centerR + dr;
      const c = centerC + dc;
      if (isFunc[r][c]) return;
    }
  }
  for (let dr = -2; dr <= 2; dr += 1) {
    for (let dc = -2; dc <= 2; dc += 1) {
      const dist = Math.max(Math.abs(dr), Math.abs(dc));
      modules[centerR + dr][centerC + dc] = dist === 0 || dist === 2;
      isFunc[centerR + dr][centerC + dc] = true;
    }
  }
}

function writeFormatBits(modules: boolean[][], mask: number) {
  const size = modules.length;
  const bits = FORMAT_BITS_M[mask];
  for (let i = 0; i <= 5; i += 1) modules[8][i] = ((bits >> (14 - i)) & 1) === 1;
  modules[8][7] = ((bits >> 8) & 1) === 1;
  modules[8][8] = ((bits >> 7) & 1) === 1;
  modules[7][8] = ((bits >> 6) & 1) === 1;
  for (let i = 9; i < 15; i += 1) modules[14 - i][8] = ((bits >> (14 - i)) & 1) === 1;

  for (let i = 0; i < 8; i += 1) modules[8][size - 1 - i] = ((bits >> i) & 1) === 1;
  for (let i = 8; i < 15; i += 1) modules[size - 15 + i][8] = ((bits >> i) & 1) === 1;
  modules[size - 8][8] = true;
}

function maskBit(mask: number, r: number, c: number): boolean {
  switch (mask) {
    case 0:
      return (r + c) % 2 === 0;
    case 1:
      return r % 2 === 0;
    case 2:
      return c % 3 === 0;
    case 3:
      return (r + c) % 3 === 0;
    case 4:
      return (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0;
    case 5:
      return ((r * c) % 2) + ((r * c) % 3) === 0;
    case 6:
      return (((r * c) % 2) + ((r * c) % 3)) % 2 === 0;
    default:
      return (((r + c) % 2) + ((r * c) % 3)) % 2 === 0;
  }
}

function penaltyScore(grid: boolean[][]): number {
  const n = grid.length;
  let score = 0;
  for (let r = 0; r < n; r += 1) {
    let run = 1;
    for (let c = 1; c < n; c += 1) {
      if (grid[r][c] === grid[r][c - 1]) {
        run += 1;
        if (run === 5) score += 3;
        else if (run > 5) score += 1;
      } else {
        run = 1;
      }
    }
  }
  for (let c = 0; c < n; c += 1) {
    let run = 1;
    for (let r = 1; r < n; r += 1) {
      if (grid[r][c] === grid[r - 1][c]) {
        run += 1;
        if (run === 5) score += 3;
        else if (run > 5) score += 1;
      } else {
        run = 1;
      }
    }
  }
  for (let r = 0; r < n - 1; r += 1) {
    for (let c = 0; c < n - 1; c += 1) {
      const v = grid[r][c];
      if (v === grid[r][c + 1] && v === grid[r + 1][c] && v === grid[r + 1][c + 1]) {
        score += 3;
      }
    }
  }
  let dark = 0;
  for (let r = 0; r < n; r += 1) {
    for (let c = 0; c < n; c += 1) {
      if (grid[r][c]) dark += 1;
    }
  }
  const ratioDiff = Math.abs((dark * 100) / (n * n) - 50);
  score += Math.floor(ratioDiff / 5) * 10;
  return score;
}

/** 将 UTF-8 文本编码为 QR 矩阵（true=深色模块，false=浅色模块）。 */
export function encodeQrMatrix(text: string): boolean[][] {
  const bytes = Array.from(new TextEncoder().encode(text));
  const spec = VERSION_SPECS.find((v) => bytes.length + 2 <= v.dataCodewords);
  if (!spec) {
    throw new Error("二维码内容超出本地配对长度限制");
  }

  // 1. 构造 Byte 模式比特流
  const bits: number[] = [];
  const pushBits = (val: number, len: number) => {
    for (let i = len - 1; i >= 0; i -= 1) bits.push((val >> i) & 1);
  };
  pushBits(0b0100, 4); // Byte mode
  pushBits(bytes.length, 8);
  for (const b of bytes) pushBits(b, 8);

  const totalDataBits = spec.dataCodewords * 8;
  const termLen = Math.min(4, totalDataBits - bits.length);
  pushBits(0, termLen);
  while (bits.length % 8 !== 0) bits.push(0);

  const dataWords: number[] = [];
  for (let i = 0; i < bits.length; i += 8) {
    let val = 0;
    for (let j = 0; j < 8; j += 1) val = (val << 1) | bits[i + j];
    dataWords.push(val);
  }
  const padBytes = [0xec, 0x11];
  let padIdx = 0;
  while (dataWords.length < spec.dataCodewords) {
    dataWords.push(padBytes[padIdx % 2]);
    padIdx += 1;
  }

  // 2. 分块并交织数据码字与 Reed-Solomon 纠错码字
  const baseBlockLen = Math.floor(spec.dataCodewords / spec.blocks);
  const extraBlocks = spec.dataCodewords % spec.blocks;
  const dataBlocks: number[][] = [];
  const ecBlocks: number[][] = [];
  let offset = 0;
  for (let b = 0; b < spec.blocks; b += 1) {
    const len = baseBlockLen + (b >= spec.blocks - extraBlocks ? 1 : 0);
    const chunk = dataWords.slice(offset, offset + len);
    offset += len;
    dataBlocks.push(chunk);
    ecBlocks.push(rsRemainder(chunk, spec.ecPerBlock));
  }

  const codewords: number[] = [];
  const maxBlockLen = Math.max(...dataBlocks.map((b) => b.length));
  for (let i = 0; i < maxBlockLen; i += 1) {
    for (const block of dataBlocks) {
      if (i < block.length) codewords.push(block[i]);
    }
  }
  for (let i = 0; i < spec.ecPerBlock; i += 1) {
    for (const block of ecBlocks) {
      codewords.push(block[i]);
    }
  }

  // 3. 放置功能图形（定位图形、校正图形、定时图形、格式占位）
  const size = spec.size;
  const base: (boolean | null)[][] = Array.from({ length: size }, () =>
    new Array<boolean | null>(size).fill(null),
  );
  const isFunc: boolean[][] = Array.from({ length: size }, () =>
    new Array<boolean>(size).fill(false),
  );

  placeFinder(base, isFunc, 0, 0);
  placeFinder(base, isFunc, 0, size - 7);
  placeFinder(base, isFunc, size - 7, 0);

  for (const r of spec.alignments) {
    for (const c of spec.alignments) {
      placeAlignment(base, isFunc, r, c);
    }
  }

  for (let i = 8; i < size - 8; i += 1) {
    base[6][i] = i % 2 === 0;
    isFunc[6][i] = true;
    base[i][6] = i % 2 === 0;
    isFunc[i][6] = true;
  }

  // 预留格式区占位
  for (let i = 0; i < 9; i += 1) {
    if (!isFunc[8][i]) {
      base[8][i] = false;
      isFunc[8][i] = true;
    }
    if (!isFunc[i][8]) {
      base[i][8] = false;
      isFunc[i][8] = true;
    }
  }
  for (let i = size - 8; i < size; i += 1) {
    base[8][i] = false;
    isFunc[8][i] = true;
    base[i][8] = false;
    isFunc[i][8] = true;
  }
  base[size - 8][8] = true;
  isFunc[size - 8][8] = true;

  // 4. 蛇形填充数据位
  const allBits: boolean[] = [];
  for (const w of codewords) {
    for (let i = 7; i >= 0; i -= 1) allBits.push(((w >> i) & 1) === 1);
  }
  let bitIdx = 0;
  let upward = true;
  for (let right = size - 1; right >= 1; right -= 2) {
    if (right === 6) right = 5;
    for (let step = 0; step < size; step += 1) {
      const r = upward ? size - 1 - step : step;
      for (let dx = 0; dx < 2; dx += 1) {
        const c = right - dx;
        if (!isFunc[r][c]) {
          base[r][c] = bitIdx < allBits.length ? allBits[bitIdx] : false;
          bitIdx += 1;
        }
      }
    }
    upward = !upward;
  }

  // 5. 择优选择惩罚最低的掩码（0..7）
  let bestMask = 0;
  let bestScore = Number.POSITIVE_INFINITY;
  let bestGrid: boolean[][] = [];
  for (let mask = 0; mask < 8; mask += 1) {
    const candidate = base.map((row, r) =>
      row.map((cell, c) => {
        const v = Boolean(cell);
        return isFunc[r][c] ? v : maskBit(mask, r, c) ? !v : v;
      }),
    );
    writeFormatBits(candidate, mask);
    const sc = penaltyScore(candidate);
    if (sc < bestScore) {
      bestScore = sc;
      bestMask = mask;
      bestGrid = candidate;
    }
  }
  void bestMask;
  return bestGrid;
}

/** 将 QR 矩阵转为紧凑单路径 SVG path（含 quiet zone 偏移）。 */
export function qrMatrixToSvgPath(matrix: boolean[][], quietZone = 4): { viewBox: number; path: string } {
  const n = matrix.length;
  const parts: string[] = [];
  for (let r = 0; r < n; r += 1) {
    for (let c = 0; c < n; c += 1) {
      if (matrix[r][c]) {
        parts.push(`M${c + quietZone},${r + quietZone}h1v1h-1z`);
      }
    }
  }
  return { viewBox: n + quietZone * 2, path: parts.join("") };
}
