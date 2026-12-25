    (() => {
      "use strict";

      // ---------- Constants & Exact Coaxial Tetrahedron Basis ----------
      const SQRT2 = Math.SQRT2;
      const SQRT3 = Math.sqrt(3);
      const R_BASE = (2 * SQRT2) / 3;
      const TETRA_VOLUME = (8 * SQRT3) / 27;
      const SLICE_R = SQRT2 / 2;
      const EPS = 1e-6;
      const BASE_OMEGA = 0.28;
      const BREATH_PERIOD = 38.0;

      // Chladni dual-triad harmonic constants
      const D_CHORD = 0.30;
      const KAPPA_BASE = Math.PI / (2 * D_CHORD);
      const DELTA_PHASE = Math.PI / 3;
      const BASE_TONE_HZ = 110.0;
      const HARMONICS = [
        { label: "H1", mult: 1.0, radAmp: 0.0, radFreq: 0.0 },
        { label: "H2", mult: 1.68, radAmp: 0.13, radFreq: 3.8 },
        { label: "H3", mult: 2.36, radAmp: 0.17, radFreq: 6.2 }
      ];
      const VIEW_PRESETS = [
        { label: "ISO", pitch: 0.56, camDist: 2.92 },
        { label: "GRAZE", pitch: 0.24, camDist: 2.62 },
        { label: "PLAN", pitch: 1.46, camDist: 3.08 }
      ];

      const GRID_N = 96;
      const GRID_CELLS = GRID_N * GRID_N;
      const DUNE_N = 128;
      const DUNE_CELLS = DUNE_N * DUNE_N;
      const WAVE_GRID_N = 26;
      const BEZEL_SEGMENTS = 72;
      const BEZEL_H = 0.048;
      const PLATE_R = 0.93;
      const BEZEL_R = PLATE_R + 0.012;
      const SAND_MAX_W = 620;
      const SAND_MAX_H = 352;
      const N_GRAINS = 16384;
      const GRAIN_SEED = 0x517cc1b7;

      // Ascending tetrahedron T+ (apex at +Y)
      const BASE_A = [
        [0, 1, 0],
        [R_BASE * Math.cos(0), -1 / 3, R_BASE * Math.sin(0)],
        [R_BASE * Math.cos((2 * Math.PI) / 3), -1 / 3, R_BASE * Math.sin((2 * Math.PI) / 3)],
        [R_BASE * Math.cos((4 * Math.PI) / 3), -1 / 3, R_BASE * Math.sin((4 * Math.PI) / 3)]
      ];
      // Descending tetrahedron T- (nadir at -Y)
      const BASE_B = BASE_A.map((v) => [-v[0], -v[1], -v[2]]);

      // Analytical coaxial registration: Y=0 slice circumradius maps exactly to 2*D_CHORD
      const tY0 = BASE_A[0][1] / (BASE_A[0][1] - BASE_A[1][1]);
      const merkY0CircumR = tY0 * Math.hypot(BASE_A[1][0], BASE_A[1][2]);
      const MERK_TO_PLATE = (2 * D_CHORD) / merkY0CircumR;

      const RAW_FACES = [
        [0, 1, 2],
        [0, 2, 3],
        [0, 3, 1],
        [1, 3, 2]
      ];
      const TETRA_EDGES = [
        [0, 1], [0, 2], [0, 3],
        [1, 2], [2, 3], [3, 1]
      ];

      // Precomputed unit circle for 72-segment bezel & plate disc
      const COS_BEZ = new Float64Array(BEZEL_SEGMENTS + 1);
      const SIN_BEZ = new Float64Array(BEZEL_SEGMENTS + 1);
      for (let i = 0; i <= BEZEL_SEGMENTS; i++) {
        const a = (i / BEZEL_SEGMENTS) * Math.PI * 2;
        COS_BEZ[i] = Math.cos(a);
        SIN_BEZ[i] = Math.sin(a);
      }

      // Precomputed 26x26 standing-wave grid nodes inside PLATE_R
      const WAVE_COORDS = new Float32Array(WAVE_GRID_N);
      for (let i = 0; i < WAVE_GRID_N; i++) {
        WAVE_COORDS[i] = -PLATE_R + (2 * PLATE_R * i) / (WAVE_GRID_N - 1);
      }
      const waveSegList = [];
      for (let iz = 0; iz < WAVE_GRID_N; iz++) {
        const z = WAVE_COORDS[iz];
        for (let ix = 0; ix < WAVE_GRID_N; ix++) {
          const x = WAVE_COORDS[ix];
          if (x * x + z * z > PLATE_R * PLATE_R + 1e-6) continue;
          const idx0 = iz * WAVE_GRID_N + ix;
          if (ix + 1 < WAVE_GRID_N) {
            const x1 = WAVE_COORDS[ix + 1];
            if (x1 * x1 + z * z <= PLATE_R * PLATE_R + 1e-6) {
              waveSegList.push(idx0, idx0 + 1);
            }
          }
          if (iz + 1 < WAVE_GRID_N) {
            const z1 = WAVE_COORDS[iz + 1];
            if (x * x + z1 * z1 <= PLATE_R * PLATE_R + 1e-6) {
              waveSegList.push(idx0, idx0 + WAVE_GRID_N);
            }
          }
        }
      }
      const WAVE_SEGS = new Int16Array(waveSegList);
      const WAVE_NODE_COUNT = WAVE_GRID_N * WAVE_GRID_N;
      const waveNodeX = new Float32Array(WAVE_NODE_COUNT);
      const waveNodeZ = new Float32Array(WAVE_NODE_COUNT);
      const waveNodeU = new Float32Array(WAVE_NODE_COUNT);
      const waveNodeSX = new Float32Array(WAVE_NODE_COUNT);
      const waveNodeSY = new Float32Array(WAVE_NODE_COUNT);
      for (let iz = 0; iz < WAVE_GRID_N; iz++) {
        const z = WAVE_COORDS[iz];
        const row = iz * WAVE_GRID_N;
        for (let ix = 0; ix < WAVE_GRID_N; ix++) {
          waveNodeX[row + ix] = WAVE_COORDS[ix];
          waveNodeZ[row + ix] = z;
        }
      }

      function sub3(a, b) {
        return [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
      }
      function dot3(a, b) {
        return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
      }
      function cross3(a, b) {
        return [
          a[1] * b[2] - a[2] * b[1],
          a[2] * b[0] - a[0] * b[2],
          a[0] * b[1] - a[1] * b[0]
        ];
      }
      function len3(v) {
        return Math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
      }
      function norm3(v) {
        const l = len3(v) || 1;
        return [v[0] / l, v[1] / l, v[2] / l];
      }

      function buildOutwardFaces(verts) {
        return RAW_FACES.map(([ia, ib, ic]) => {
          const a = verts[ia];
          const b = verts[ib];
          const c = verts[ic];
          const n = cross3(sub3(b, a), sub3(c, a));
          if (dot3(n, a) < 0) return [ia, ic, ib];
          return [ia, ib, ic];
        });
      }

      const FACES_A = buildOutwardFaces(BASE_A);
      const FACES_B = buildOutwardFaces(BASE_B);

      // Standard XZ-plane CCW rotation: matches (cos(ang), sin(ang)) triad azimuth exactly
      function rotY(v, cosT, sinT) {
        return [
          v[0] * cosT - v[2] * sinT,
          v[1],
          v[0] * sinT + v[2] * cosT
        ];
      }

      function computeTetraWorld(baseVerts, faceIndices, angle) {
        const c = Math.cos(angle);
        const s = Math.sin(angle);
        const verts = baseVerts.map((v) => rotY(v, c, s));
        const faces = faceIndices.map(([ia, ib, ic]) => {
          const a = verts[ia];
          const b = verts[ib];
          const cc = verts[ic];
          const n = norm3(cross3(sub3(b, a), sub3(cc, a)));
          const d = dot3(n, a);
          return { verts: [a, b, cc], n, d };
        });
        return { verts, faces };
      }

      function polyArea3D(pts) {
        if (pts.length < 3) return 0;
        const p0 = pts[0];
        let sx = 0, sy = 0, sz = 0;
        for (let i = 1; i < pts.length - 1; i++) {
          const p1 = pts[i];
          const p2 = pts[i + 1];
          const ax = p1[0] - p0[0], ay = p1[1] - p0[1], az = p1[2] - p0[2];
          const bx = p2[0] - p0[0], by = p2[1] - p0[1], bz = p2[2] - p0[2];
          sx += ay * bz - az * by;
          sy += az * bx - ax * bz;
          sz += ax * by - ay * bx;
        }
        return 0.5 * Math.sqrt(sx * sx + sy * sy + sz * sz);
      }

      function polyCentroid(pts) {
        let x = 0, y = 0, z = 0;
        const inv = 1 / pts.length;
        for (let i = 0; i < pts.length; i++) {
          x += pts[i][0];
          y += pts[i][1];
          z += pts[i][2];
        }
        return [x * inv, y * inv, z * inv];
      }

      // Sutherland-Hodgman split against plane: n . X - d <= 0 is INSIDE
      function splitPolyByPlane(verts, nx, ny, nz, d) {
        const len = verts.length;
        if (len < 3) return { inside: null, outside: null };

        const dists = new Array(len);
        const cls = new Array(len);
        let hasIn = false;
        let hasOut = false;

        for (let i = 0; i < len; i++) {
          const v = verts[i];
          const s = nx * v[0] + ny * v[1] + nz * v[2] - d;
          dists[i] = s;
          if (s < -EPS) {
            cls[i] = -1;
            hasIn = true;
          } else if (s > EPS) {
            cls[i] = 1;
            hasOut = true;
          } else {
            cls[i] = 0;
          }
        }

        if (!hasOut) return { inside: verts, outside: null };
        if (!hasIn) return { inside: null, outside: verts };

        const inPts = [];
        const outPts = [];

        for (let i = 0; i < len; i++) {
          const j = (i + 1) % len;
          const a = verts[i];
          const b = verts[j];
          const ca = cls[i];
          const cb = cls[j];

          if (ca === -1) {
            inPts.push(a);
          } else if (ca === 1) {
            outPts.push(a);
          } else {
            inPts.push(a);
            outPts.push(a);
          }

          if ((ca === -1 && cb === 1) || (ca === 1 && cb === -1)) {
            const t = dists[i] / (dists[i] - dists[j]);
            const p = [
              a[0] + (b[0] - a[0]) * t,
              a[1] + (b[1] - a[1]) * t,
              a[2] + (b[2] - a[2]) * t
            ];
            inPts.push(p);
            outPts.push(p);
          }
        }

        return {
          inside: inPts.length >= 3 && polyArea3D(inPts) > 1e-8 ? inPts : null,
          outside: outPts.length >= 3 && polyArea3D(outPts) > 1e-8 ? outPts : null
        };
      }

      function splitSegmentByY0(a, b, subList, supraList) {
        const ya = a[1];
        const yb = b[1];
        const inA = ya <= EPS;
        const inB = yb <= EPS;
        const outA = ya >= -EPS;
        const outB = yb >= -EPS;
        if (inA && inB) {
          subList.push({ a, b, mid: [0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]), 0.5 * (a[2] + b[2])] });
          return;
        }
        if (outA && outB) {
          supraList.push({ a, b, mid: [0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]), 0.5 * (a[2] + b[2])] });
          return;
        }
        const t = ya / (ya - yb);
        const p = [a[0] + (b[0] - a[0]) * t, 0, a[2] + (b[2] - a[2]) * t];
        if (ya < 0) {
          subList.push({ a, b: p, mid: [0.5 * (a[0] + p[0]), 0.5 * a[1], 0.5 * (a[2] + p[2])] });
          supraList.push({ a: p, b, mid: [0.5 * (p[0] + b[0]), 0.5 * b[1], 0.5 * (p[2] + b[2])] });
        } else {
          supraList.push({ a, b: p, mid: [0.5 * (a[0] + p[0]), 0.5 * a[1], 0.5 * (a[2] + p[2])] });
          subList.push({ a: p, b, mid: [0.5 * (p[0] + b[0]), 0.5 * b[1], 0.5 * (p[2] + b[2])] });
        }
      }

      function splitFaceByTetra(face, otherFaces, owner) {
        let pool = [{ verts: face.verts, isCore: true }];
        for (let p = 0; p < 4; p++) {
          const pl = otherFaces[p];
          const nx = pl.n[0], ny = pl.n[1], nz = pl.n[2], d = pl.d;
          const next = [];
          for (let k = 0; k < pool.length; k++) {
            const frag = pool[k];
            const res = splitPolyByPlane(frag.verts, nx, ny, nz, d);
            if (frag.isCore) {
              if (res.inside) next.push({ verts: res.inside, isCore: true });
              if (res.outside) next.push({ verts: res.outside, isCore: false });
            } else {
              if (res.inside) next.push({ verts: res.inside, isCore: false });
              if (res.outside) next.push({ verts: res.outside, isCore: false });
            }
          }
          pool = next;
        }
        return pool.map((frag) => ({
          verts: frag.verts,
          n: face.n,
          owner,
          isCore: frag.isCore,
          centroid: polyCentroid(frag.verts)
        }));
      }

      function quantizeKey(v) {
        const q = (x) => {
          const r = Math.round(x * 10000);
          return r === 0 ? 0 : r;
        };
        return `${q(v[0])},${q(v[1])},${q(v[2])}`;
      }

      function computeMerkabaCSG(theta) {
        const tPlus = computeTetraWorld(BASE_A, FACES_A, theta);
        const tMinus = computeTetraWorld(BASE_B, FACES_B, -theta);

        const fragments = [];
        let coreAreaSum = 0;
        const seamMap = new Map();

        for (let i = 0; i < 4; i++) {
          const fragsA = splitFaceByTetra(tPlus.faces[i], tMinus.faces, 1);
          for (let k = 0; k < fragsA.length; k++) {
            const f = fragsA[k];
            fragments.push(f);
            if (f.isCore) {
              coreAreaSum += polyArea3D(f.verts);
              const pts = f.verts;
              for (let e = 0; e < pts.length; e++) {
                const a = pts[e];
                const b = pts[(e + 1) % pts.length];
                const mx = 0.5 * (a[0] + b[0]);
                const my = 0.5 * (a[1] + b[1]);
                const mz = 0.5 * (a[2] + b[2]);
                let onOther = false;
                for (let j = 0; j < 4; j++) {
                  const pl = tMinus.faces[j];
                  if (Math.abs(pl.n[0] * mx + pl.n[1] * my + pl.n[2] * mz - pl.d) < 1e-4) {
                    onOther = true;
                    break;
                  }
                }
                if (onOther) {
                  const ka = quantizeKey(a);
                  const kb = quantizeKey(b);
                  if (ka !== kb) {
                    const key = ka < kb ? `${ka}|${kb}` : `${kb}|${ka}`;
                    if (!seamMap.has(key)) {
                      seamMap.set(key, { a, b, mid: [mx, my, mz] });
                    }
                  }
                }
              }
            }
          }
        }

        for (let i = 0; i < 4; i++) {
          const fragsB = splitFaceByTetra(tMinus.faces[i], tPlus.faces, -1);
          for (let k = 0; k < fragsB.length; k++) {
            const f = fragsB[k];
            fragments.push(f);
            if (f.isCore) coreAreaSum += polyArea3D(f.verts);
          }
        }

        const coreVolume = coreAreaSum / 9;
        const coreVolPct = (coreVolume / TETRA_VOLUME) * 100;
        const seams = Array.from(seamMap.values());

        return { tPlus, tMinus, fragments, seams, coreVolume, coreVolPct };
      }

      // Build cached Y=0 split geometry in MERK_TO_PLATE coaxial world coordinates
      function buildSplitCache(theta, target) {
        const csg = computeMerkabaCSG(theta);
        const slice = computeSlicePolys(theta);
        const s = MERK_TO_PLATE;

        const subFrags = [];
        const supraFrags = [];
        for (let i = 0; i < csg.fragments.length; i++) {
          const f = csg.fragments[i];
          const scaledVerts = new Array(f.verts.length);
          for (let v = 0; v < f.verts.length; v++) {
            const p = f.verts[v];
            scaledVerts[v] = [p[0] * s, p[1] * s, p[2] * s];
          }
          const res = splitPolyByPlane(scaledVerts, 0, 1, 0, 0);
          if (res.inside) {
            subFrags.push({
              verts: res.inside,
              n: f.n,
              owner: f.owner,
              isCore: f.isCore,
              centroid: polyCentroid(res.inside)
            });
          }
          if (res.outside) {
            supraFrags.push({
              verts: res.outside,
              n: f.n,
              owner: f.owner,
              isCore: f.isCore,
              centroid: polyCentroid(res.outside)
            });
          }
        }

        const subSeams = [];
        const supraSeams = [];
        for (let i = 0; i < csg.seams.length; i++) {
          const sm = csg.seams[i];
          const a = [sm.a[0] * s, sm.a[1] * s, sm.a[2] * s];
          const b = [sm.b[0] * s, sm.b[1] * s, sm.b[2] * s];
          splitSegmentByY0(a, b, subSeams, supraSeams);
        }

        const scaledVertsA = csg.tPlus.verts.map((p) => [p[0] * s, p[1] * s, p[2] * s]);
        const scaledVertsB = csg.tMinus.verts.map((p) => [p[0] * s, p[1] * s, p[2] * s]);
        const subWiresA = [];
        const supraWiresA = [];
        const subWiresB = [];
        const supraWiresB = [];
        for (let i = 0; i < TETRA_EDGES.length; i++) {
          const [ia, ib] = TETRA_EDGES[i];
          splitSegmentByY0(scaledVertsA[ia], scaledVertsA[ib], subWiresA, supraWiresA);
          splitSegmentByY0(scaledVertsB[ia], scaledVertsB[ib], subWiresB, supraWiresB);
        }

        const scaledFacesA = csg.tPlus.faces.map((f) => ({ n: f.n, d: f.d * s }));
        const scaledFacesB = csg.tMinus.faces.map((f) => ({ n: f.n, d: f.d * s }));

        target.theta = theta;
        target.csg = csg;
        target.slice = slice;
        target.subFrags = subFrags;
        target.supraFrags = supraFrags;
        target.subSeams = subSeams;
        target.supraSeams = supraSeams;
        target.subWiresA = subWiresA;
        target.supraWiresA = supraWiresA;
        target.subWiresB = subWiresB;
        target.supraWiresB = supraWiresB;
        target.scaledFacesA = scaledFacesA;
        target.scaledFacesB = scaledFacesB;
        return target;
      }

      // Cyrus-Beck convex ray test (zero-alloc)
      function rayOccludedByTetra(origin, dx, dy, dz, tetraFaces) {
        let tMin = 1e-4;
        let tMax = 1.0;
        const ox = origin[0], oy = origin[1], oz = origin[2];
        for (let j = 0; j < 4; j++) {
          const n = tetraFaces[j].n;
          const d = tetraFaces[j].d;
          const denom = n[0] * dx + n[1] * dy + n[2] * dz;
          const num = d - (n[0] * ox + n[1] * oy + n[2] * oz);
          if (Math.abs(denom) < 1e-8) {
            if (num < -1e-6) return false;
          } else {
            const t = num / denom;
            if (denom > 0) {
              if (t < tMax) tMax = t;
            } else {
              if (t > tMin) tMin = t;
            }
            if (tMin > tMax - 1e-5) return false;
          }
        }
        return (tMax - tMin) > 2e-3;
      }

      function clipPoly2DByLine(poly, ax, ay, bx, by) {
        if (poly.length < 3) return [];
        const ex = bx - ax;
        const ey = by - ay;
        const out = [];
        for (let i = 0; i < poly.length; i++) {
          const p = poly[i];
          const q = poly[(i + 1) % poly.length];
          const sp = ex * (p[1] - ay) - ey * (p[0] - ax);
          const sq = ex * (q[1] - ay) - ey * (q[0] - ax);
          const inP = sp >= -1e-7;
          const inQ = sq >= -1e-7;
          if (inP && inQ) {
            out.push(q);
          } else if (inP && !inQ) {
            const t = sp / (sp - sq);
            out.push([p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t]);
          } else if (!inP && inQ) {
            const t = sp / (sp - sq);
            out.push([p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t]);
            out.push(q);
          }
        }
        return out;
      }

      function computeSlicePolys(theta) {
        const triA = [];
        const triB = [];
        for (let k = 0; k < 3; k++) {
          const angA = (2 * Math.PI * k) / 3 + theta;
          const angB = (2 * Math.PI * k) / 3 + Math.PI - theta;
          triA.push([Math.cos(angA), Math.sin(angA)]);
          triB.push([Math.cos(angB), Math.sin(angB)]);
        }
        let inter = triA.slice();
        for (let i = 0; i < 3; i++) {
          const a = triB[i];
          const b = triB[(i + 1) % 3];
          inter = clipPoly2DByLine(inter, a[0], a[1], b[0], b[1]);
        }
        return { triA, triB, inter };
      }

      function getTwistState(theta) {
        const relDeg = (((2 * theta * 180) / Math.PI) % 120 + 120) % 120;
        const dLock = Math.min(relDeg, 120 - relDeg);
        const dEclipse = Math.abs(relDeg - 60);
        let state = "COUNTER-FLUX";
        let lockStrength = 0;
        if (dLock <= 2.5) {
          state = "STELLA LOCK";
          lockStrength = 1 - dLock / 2.5;
        } else if (dEclipse <= 2.5) {
          state = "HEX ECLIPSE";
          lockStrength = 0.55 * (1 - dEclipse / 2.5);
        }
        return { relDeg, dLock, dEclipse, state, lockStrength };
      }

      function stepSimulation(sim, rawDt) {
        const dt = Math.min(Math.max(rawDt, 0), 0.05);
        const kDrive = 1 - Math.exp(-3.5 * dt);
        sim.driveSmooth += (sim.driveTarget - sim.driveSmooth) * kDrive;
        if (sim.driveTarget === 0 && sim.driveSmooth < 0.001) {
          sim.driveSmooth = 0;
        }
        const scaledDt = sim.playing ? dt * sim.driveSmooth : 0;
        if (scaledDt > 0) {
          const harmonic = sim.detent
            ? 0.20 + 0.80 * Math.pow(Math.sin(6 * sim.theta), 2)
            : 1.0;
          sim.theta += BASE_OMEGA * harmonic * scaledDt;
          sim.wavePhase += scaledDt * 4.2;
          sim.breathPhase += (scaledDt * 2 * Math.PI) / BREATH_PERIOD;
          sim.toneDrift = (sim.toneDrift || 0) + scaledDt;
        }
        const kCam = 1 - Math.exp(-9 * dt);
        sim.yaw += (sim.yawTarget - sim.yaw) * kCam;
        if (sim.pitch !== undefined && sim.pitchTarget !== undefined) {
          sim.pitch += (sim.pitchTarget - sim.pitch) * kCam;
        } else if (sim.pitchOffset !== undefined && sim.pitchTarget !== undefined) {
          sim.pitchOffset += (sim.pitchTarget - sim.pitchOffset) * kCam;
        }
        if (sim.camDist !== undefined && sim.camDistTarget !== undefined) {
          sim.camDist += (sim.camDistTarget - sim.camDist) * kCam;
        }
        return scaledDt;
      }

      // ---------- Deterministic PRNG & Dual-Triad Chladni Kernel ----------
      function mulberry32(seed) {
        let a = seed >>> 0;
        return () => {
          a = (a + 0x6D2B79F5) >>> 0;
          let t = Math.imul(a ^ (a >>> 15), 1 | a);
          t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
          return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
        };
      }

      function evalChladniField(x, z, theta, coreVolPct, harmonicIdx) {
        const mode = HARMONICS[harmonicIdx] || HARMONICS[0];
        const kappa = KAPPA_BASE * mode.mult;
        const rho = Math.max(0, Math.min(1, (59.375 - coreVolPct) / 9.375));
        const pistonBias = (SQRT3 / 8) * rho;

        const a0 = theta;
        const a1 = (2 * Math.PI) / 3 + theta;
        const a2 = (4 * Math.PI) / 3 + theta;
        const u0px = Math.cos(a0), u0pz = Math.sin(a0);
        const u1px = Math.cos(a1), u1pz = Math.sin(a1);
        const u2px = Math.cos(a2), u2pz = Math.sin(a2);

        const p0 = kappa * (u0px * x + u0pz * z) + DELTA_PHASE;
        const p1 = kappa * (u1px * x + u1pz * z) + DELTA_PHASE;
        const p2 = kappa * (u2px * x + u2pz * z) + DELTA_PHASE;

        const sp0 = Math.sin(p0), cp0 = Math.cos(p0);
        const sp1 = Math.sin(p1), cp1 = Math.cos(p1);
        const sp2 = Math.sin(p2), cp2 = Math.cos(p2);

        const lamPlus = sp0 * sp1 * sp2;
        const gp0 = cp0 * sp1 * sp2;
        const gp1 = sp0 * cp1 * sp2;
        const gp2 = sp0 * sp1 * cp2;
        const dLamPlusX = kappa * (gp0 * u0px + gp1 * u1px + gp2 * u2px);
        const dLamPlusZ = kappa * (gp0 * u0pz + gp1 * u1pz + gp2 * u2pz);

        const b0 = Math.PI - theta;
        const b1 = (2 * Math.PI) / 3 + Math.PI - theta;
        const b2 = (4 * Math.PI) / 3 + Math.PI - theta;
        const u0mx = Math.cos(b0), u0mz = Math.sin(b0);
        const u1mx = Math.cos(b1), u1mz = Math.sin(b1);
        const u2mx = Math.cos(b2), u2mz = Math.sin(b2);

        const m0 = kappa * (u0mx * x + u0mz * z) + DELTA_PHASE;
        const m1 = kappa * (u1mx * x + u1mz * z) + DELTA_PHASE;
        const m2 = kappa * (u2mx * x + u2mz * z) + DELTA_PHASE;

        const sm0 = Math.sin(m0), cm0 = Math.cos(m0);
        const sm1 = Math.sin(m1), cm1 = Math.cos(m1);
        const sm2 = Math.sin(m2), cm2 = Math.cos(m2);

        const lamMinus = sm0 * sm1 * sm2;
        const gm0 = cm0 * sm1 * sm2;
        const gm1 = sm0 * cm1 * sm2;
        const gm2 = sm0 * sm1 * cm2;
        const dLamMinusX = kappa * (gm0 * u0mx + gm1 * u1mx + gm2 * u2mx);
        const dLamMinusZ = kappa * (gm0 * u0mz + gm1 * u1mz + gm2 * u2mz);

        let radTerm = 0;
        let dRadX = 0;
        let dRadZ = 0;
        if (mode.radAmp > 0) {
          const r2 = x * x + z * z;
          const arg = mode.radFreq * r2;
          const sR = Math.sin(arg);
          radTerm = mode.radAmp * Math.cos(arg);
          const coeff = -2 * mode.radAmp * mode.radFreq * sR;
          dRadX = coeff * x;
          dRadZ = coeff * z;
        }

        return {
          u: 0.5 * (lamPlus + lamMinus) + pistonBias + radTerm,
          ux: 0.5 * (dLamPlusX + dLamMinusX) + dRadX,
          uz: 0.5 * (dLamPlusZ + dLamMinusZ) + dRadZ
        };
      }

      function createFieldGrid() {
        return {
          n: GRID_N,
          u: new Float32Array(GRID_CELLS),
          ux: new Float32Array(GRID_CELLS),
          uz: new Float32Array(GRID_CELLS),
          cachedTheta: NaN,
          cachedHarmonic: -1,
          cachedCoreVolPct: NaN,
          version: 0
        };
      }

      function buildFieldGrid(theta, coreVolPct, harmonicIdx, outGrid) {
        const g = outGrid || createFieldGrid();
        const mode = HARMONICS[harmonicIdx] || HARMONICS[0];
        const kappa = KAPPA_BASE * mode.mult;
        const rho = Math.max(0, Math.min(1, (59.375 - coreVolPct) / 9.375));
        const pistonBias = (SQRT3 / 8) * rho;
        const radAmp = mode.radAmp;
        const radFreq = mode.radFreq;

        const a0 = theta;
        const a1 = (2 * Math.PI) / 3 + theta;
        const a2 = (4 * Math.PI) / 3 + theta;
        const u0px = Math.cos(a0), u0pz = Math.sin(a0);
        const u1px = Math.cos(a1), u1pz = Math.sin(a1);
        const u2px = Math.cos(a2), u2pz = Math.sin(a2);

        const b0 = Math.PI - theta;
        const b1 = (2 * Math.PI) / 3 + Math.PI - theta;
        const b2 = (4 * Math.PI) / 3 + Math.PI - theta;
        const u0mx = Math.cos(b0), u0mz = Math.sin(b0);
        const u1mx = Math.cos(b1), u1mz = Math.sin(b1);
        const u2mx = Math.cos(b2), u2mz = Math.sin(b2);

        const n = g.n;
        const invNm1 = 2 / (n - 1);
        const gU = g.u;
        const gUx = g.ux;
        const gUz = g.uz;

        for (let iz = 0; iz < n; iz++) {
          const z = iz * invNm1 - 1;
          const z2 = z * z;
          const row = iz * n;
          for (let ix = 0; ix < n; ix++) {
            const x = ix * invNm1 - 1;

            const p0 = kappa * (u0px * x + u0pz * z) + DELTA_PHASE;
            const p1 = kappa * (u1px * x + u1pz * z) + DELTA_PHASE;
            const p2 = kappa * (u2px * x + u2pz * z) + DELTA_PHASE;
            const sp0 = Math.sin(p0), cp0 = Math.cos(p0);
            const sp1 = Math.sin(p1), cp1 = Math.cos(p1);
            const sp2 = Math.sin(p2), cp2 = Math.cos(p2);
            const lamP = sp0 * sp1 * sp2;
            const gp0 = cp0 * sp1 * sp2;
            const gp1 = sp0 * cp1 * sp2;
            const gp2 = sp0 * sp1 * cp2;

            const m0 = kappa * (u0mx * x + u0mz * z) + DELTA_PHASE;
            const m1 = kappa * (u1mx * x + u1mz * z) + DELTA_PHASE;
            const m2 = kappa * (u2mx * x + u2mz * z) + DELTA_PHASE;
            const sm0 = Math.sin(m0), cm0 = Math.cos(m0);
            const sm1 = Math.sin(m1), cm1 = Math.cos(m1);
            const sm2 = Math.sin(m2), cm2 = Math.cos(m2);
            const lamM = sm0 * sm1 * sm2;
            const gm0 = cm0 * sm1 * sm2;
            const gm1 = sm0 * cm1 * sm2;
            const gm2 = sm0 * sm1 * cm2;

            let val = 0.5 * (lamP + lamM) + pistonBias;
            let dx = 0.5 * kappa * (gp0 * u0px + gp1 * u1px + gp2 * u2px + gm0 * u0mx + gm1 * u1mx + gm2 * u2mx);
            let dz = 0.5 * kappa * (gp0 * u0pz + gp1 * u1pz + gp2 * u2pz + gm0 * u0mz + gm1 * u1mz + gm2 * u2mz);

            if (radAmp > 0) {
              const arg = radFreq * (x * x + z2);
              const coeff = -2 * radAmp * radFreq * Math.sin(arg);
              val += radAmp * Math.cos(arg);
              dx += coeff * x;
              dz += coeff * z;
            }

            const idx = row + ix;
            gU[idx] = val;
            gUx[idx] = dx;
            gUz[idx] = dz;
          }
        }

        g.cachedTheta = theta;
        g.cachedHarmonic = harmonicIdx;
        g.cachedCoreVolPct = coreVolPct;
        g.version = (g.version || 0) + 1;
        return g;
      }

      function createGrainSystem(count, seed) {
        const n = count || N_GRAINS;
        const rng = mulberry32(seed === undefined ? GRAIN_SEED : seed);
        const grains = {
          count: n,
          x: new Float32Array(n),
          z: new Float32Array(n),
          vx: new Float32Array(n),
          vz: new Float32Array(n),
          bias: new Float32Array(n),
          angle: new Float32Array(n),
          cosA: new Float32Array(n),
          sinA: new Float32Array(n),
          lastU: new Float32Array(n),
          lastDiff: new Float32Array(n),
          cacheValid: false
        };
        scatterGrains(grains, rng);
        return grains;
      }

      function scatterGrains(grains, rng) {
        const n = grains.count;
        const gx = grains.x;
        const gz = grains.z;
        const gvx = grains.vx;
        const gvz = grains.vz;
        const gBias = grains.bias;
        const gAngle = grains.angle;
        const gCos = grains.cosA;
        const gSin = grains.sinA;
        for (let i = 0; i < n; i++) {
          const r = PLATE_R * Math.sqrt(rng());
          const phi = rng() * Math.PI * 2;
          gx[i] = Math.cos(phi) * r;
          gz[i] = Math.sin(phi) * r;
          gvx[i] = 0;
          gvz[i] = 0;
          gBias[i] = (rng() + rng() - 1.0) * 0.028;
          const ang = rng() * Math.PI * 2;
          gAngle[i] = ang;
          gCos[i] = Math.cos(ang);
          gSin[i] = Math.sin(ang);
        }
        grains.cacheValid = false;
      }

      function refreshGrainFieldCache(grains, grid) {
        const n = grains.count;
        const gx = grains.x;
        const gz = grains.z;
        const gBias = grains.bias;
        const gLU = grains.lastU;
        const gLD = grains.lastDiff;
        const gn = grid.n;
        const gn1 = gn - 1;
        const gn2 = gn - 2;
        const scale = 0.5 * gn1;
        const gU = grid.u;

        for (let i = 0; i < n; i++) {
          let fx = (gx[i] + 1) * scale;
          let fz = (gz[i] + 1) * scale;
          if (fx < 0) fx = 0; else if (fx > gn1) fx = gn1;
          if (fz < 0) fz = 0; else if (fz > gn1) fz = gn1;
          let ix = fx | 0;
          let iz = fz | 0;
          if (ix > gn2) ix = gn2;
          if (iz > gn2) iz = gn2;
          const tx = fx - ix;
          const tz = fz - iz;
          const r0 = iz * gn + ix;
          const r1 = r0 + gn;
          const u0 = gU[r0] + (gU[r0 + 1] - gU[r0]) * tx;
          const u1 = gU[r1] + (gU[r1 + 1] - gU[r1]) * tx;
          const u = u0 + (u1 - u0) * tz;
          gLU[i] = u;
          gLD[i] = u - gBias[i];
        }
        grains.cacheValid = true;
      }

      function measureNodalLock(grains, grid) {
        const n = grains.count;
        const gx = grains.x;
        const gz = grains.z;
        const gBias = grains.bias;
        const gn = grid.n;
        const gn1 = gn - 1;
        const gn2 = gn - 2;
        const scale = 0.5 * gn1;
        const gU = grid.u;
        let locked = 0;
        let absSum = 0;

        for (let i = 0; i < n; i++) {
          let fx = (gx[i] + 1) * scale;
          let fz = (gz[i] + 1) * scale;
          if (fx < 0) fx = 0; else if (fx > gn1) fx = gn1;
          if (fz < 0) fz = 0; else if (fz > gn1) fz = gn1;
          let ix = fx | 0;
          let iz = fz | 0;
          if (ix > gn2) ix = gn2;
          if (iz > gn2) iz = gn2;
          const tx = fx - ix;
          const tz = fz - iz;
          const row0 = iz * gn + ix;
          const row1 = row0 + gn;
          const u0 = gU[row0] + (gU[row0 + 1] - gU[row0]) * tx;
          const u1 = gU[row1] + (gU[row1 + 1] - gU[row1]) * tx;
          const u = u0 + (u1 - u0) * tz;
          const ad = Math.abs(u - gBias[i]);
          absSum += ad;
          if (ad < 0.055) locked++;
        }

        return {
          nodalLockPct: (100 * locked) / n,
          meanAbsDiff: absSum / n
        };
      }

      function stepGrains(grains, grid, scaledDt, phase) {
        if (scaledDt <= 0) return 0;

        const n = grains.count;
        const gx = grains.x;
        const gz = grains.z;
        const gvx = grains.vx;
        const gvz = grains.vz;
        const gBias = grains.bias;
        const gCos = grains.cosA;
        const gSin = grains.sinA;
        const gLU = grains.lastU;
        const gLD = grains.lastDiff;

        const gn = grid.n;
        const gn1 = gn - 1;
        const gn2 = gn - 2;
        const scale = 0.5 * gn1;
        const gU = grid.u;
        const gUx = grid.ux;
        const gUz = grid.uz;

        const damp = Math.exp(-14.0 * scaledDt);
        const rMax = PLATE_R;
        const rMax2 = rMax * rMax;
        const phaseShift = phase * 1.7;
        const cosP = Math.cos(phaseShift);
        const sinP = Math.sin(phaseShift);
        let locked = 0;

        for (let i = 0; i < n; i++) {
          let x = gx[i];
          let z = gz[i];

          let fxG = (x + 1) * scale;
          let fzG = (z + 1) * scale;
          if (fxG < 0) fxG = 0; else if (fxG > gn1) fxG = gn1;
          if (fzG < 0) fzG = 0; else if (fzG > gn1) fzG = gn1;
          let ix = fxG | 0;
          let iz = fzG | 0;
          if (ix > gn2) ix = gn2;
          if (iz > gn2) iz = gn2;
          const tx = fxG - ix;
          const tz = fzG - iz;
          const r0 = iz * gn + ix;
          const r1 = r0 + gn;

          const u0 = gU[r0] + (gU[r0 + 1] - gU[r0]) * tx;
          const u1 = gU[r1] + (gU[r1 + 1] - gU[r1]) * tx;
          const u = u0 + (u1 - u0) * tz;

          const ux0 = gUx[r0] + (gUx[r0 + 1] - gUx[r0]) * tx;
          const ux1 = gUx[r1] + (gUx[r1 + 1] - gUx[r1]) * tx;
          const ux = ux0 + (ux1 - ux0) * tz;

          const uz0 = gUz[r0] + (gUz[r0 + 1] - gUz[r0]) * tx;
          const uz1 = gUz[r1] + (gUz[r1 + 1] - gUz[r1]) * tx;
          const uz = uz0 + (uz1 - uz0) * tz;

          const diff = u - gBias[i];
          const absDiff = diff < 0 ? -diff : diff;
          if (absDiff < 0.055) locked++;

          const invG = 1.0 / Math.sqrt(ux * ux + uz * uz + 0.32);
          const pull = -26.0 * diff * invG;
          let fx = pull * ux;
          let fz = pull * uz;

          const agit = 5.5 * diff * diff;
          if (agit > 1e-4) {
            const ca = gCos[i];
            const sa = gSin[i];
            fx += (ca * cosP - sa * sinP) * agit;
            fz += (sa * cosP + ca * sinP) * agit;
          }

          let vx = (gvx[i] + fx * scaledDt) * damp;
          let vz = (gvz[i] + fz * scaledDt) * damp;

          if (absDiff < 0.0045 && vx * vx + vz * vz < 1e-5) {
            vx = 0;
            vz = 0;
          } else {
            x += vx * scaledDt;
            z += vz * scaledDt;
            const d2 = x * x + z * z;
            if (d2 > rMax2) {
              const invD = rMax / Math.sqrt(d2);
              x *= invD;
              z *= invD;
              const nx = x / rMax;
              const nz = z / rMax;
              const vn = vx * nx + vz * nz;
              if (vn > 0) {
                vx -= 1.3 * vn * nx;
                vz -= 1.3 * vn * nz;
              }
            }
          }

          gx[i] = x;
          gz[i] = z;
          gvx[i] = vx;
          gvz[i] = vz;
          gLU[i] = u;
          gLD[i] = diff;
        }
        grains.cacheValid = true;
        return (100 * locked) / n;
      }

      // ---------- 3D Dune Density & Saltation Stats ----------
      const density128 = new Uint8Array(DUNE_CELLS);
      const height128 = new Float32Array(DUNE_CELLS);
      const shade128 = new Uint8Array(DUNE_CELLS);

      function buildDuneHeightfield(grains) {
        density128.fill(0);
        const gx = grains.x;
        const gz = grains.z;
        const n = grains.count;
        const scale = 63.5;

        for (let i = 0; i < n; i++) {
          let ix = ((gx[i] + 1) * scale) | 0;
          let iz = ((gz[i] + 1) * scale) | 0;
          if (ix < 1) ix = 1; else if (ix > 126) ix = 126;
          if (iz < 1) iz = 1; else if (iz > 126) iz = 126;
          const idx = (iz << 7) | ix;
          const d = density128[idx];
          if (d < 255) density128[idx] = d + 1;
        }

        // 1-pass 3x3 smoothed heightfield (all grains stay strictly inside [1..126])
        let maxH = 0;
        for (let iz = 1; iz < 127; iz++) {
          const rM = (iz - 1) << 7;
          const r0 = iz << 7;
          const rP = (iz + 1) << 7;
          for (let ix = 1; ix < 127; ix++) {
            const sum =
              density128[rM + ix - 1] + (density128[rM + ix] << 1) + density128[rM + ix + 1] +
              (density128[r0 + ix - 1] << 1) + (density128[r0 + ix] << 2) + (density128[r0 + ix + 1] << 1) +
              density128[rP + ix - 1] + (density128[rP + ix] << 1) + density128[rP + ix + 1];
            const h = sum * 0.0625;
            height128[r0 | ix] = h;
            if (h > maxH) maxH = h;
          }
        }

        // Compute directional shade bin (0..7) with crest relief against LIGHT_KEY for occupied cells
        const lkX = LIGHT_KEY[0], lkY = LIGHT_KEY[1], lkZ = LIGHT_KEY[2];
        const slopeScale = 0.34;
        const invMaxH = maxH > 0 ? 1 / maxH : 0;
        for (let iz = 1; iz < 127; iz++) {
          const r0 = iz << 7;
          for (let ix = 1; ix < 127; ix++) {
            const idx = r0 | ix;
            if (density128[idx] === 0) continue;
            const dhx = (height128[idx + 1] - height128[idx - 1]) * slopeScale;
            const dhz = (height128[idx + 128] - height128[idx - 128]) * slopeScale;
            const ndl = (-dhx * lkX + lkY - dhz * lkZ) / Math.sqrt(dhx * dhx + dhz * dhz + 1.0);
            const hNorm = height128[idx] * invMaxH;
            let sBin;
            if (ndl >= 0.84 && hNorm >= 0.42) sBin = 7;
            else if (ndl < 0.34) sBin = 0;
            else if (ndl < 0.48) sBin = 1;
            else if (ndl < 0.60) sBin = 2;
            else if (ndl < 0.72) sBin = 3;
            else if (ndl < 0.82) sBin = 4;
            else if (ndl < 0.90) sBin = 5;
            else sBin = 6;
            shade128[idx] = sBin;
          }
        }
        return maxH;
      }

      function computeSand3DStats(grains, grid, simState) {
        if (!grains.cacheValid) refreshGrainFieldCache(grains, grid);
        const maxH = buildDuneHeightfield(grains);
        const maxRidgeY = Math.min(0.062, maxH * 0.0056);
        const active = simState.playing && simState.driveSmooth > 0;
        let maxHopY = 0;
        let saltatingCount = 0;
        if (active) {
          const gLD = grains.lastDiff;
          const gCos = grains.cosA;
          const gSin = grains.sinA;
          const hopPhase = simState.wavePhase * 1.85;
          const cosH = Math.cos(hopPhase);
          const sinH = Math.sin(hopPhase);
          const ds = simState.driveSmooth;
          const n = grains.count;
          for (let i = 0; i < n; i++) {
            const diff = gLD[i];
            const absDiff = diff < 0 ? -diff : diff;
            if (absDiff > 0.018) {
              const sWave = 0.5 + 0.5 * (sinH * gCos[i] + cosH * gSin[i]);
              const hop = Math.min(0.088, 0.34 * diff * diff * ds * sWave);
              if (hop > maxHopY) maxHopY = hop;
              saltatingCount++;
            }
          }
        }
        return { maxRidgeY, maxHopY, saltatingCount };
      }

      // ---------- Theme Palettes (Sun Dog Helios Dark & Archival Light) ----------
      const DARK_PALETTE = {
        isLight: false,
        bgOuter: "#050508",
        bgWell: "#0e111d",
        plateDisc: [14, 17, 26],
        plateDiscEdge: [7, 9, 14],
        plateAlpha: 0.84,
        bezelBase: [26, 28, 36],
        bezelTop: "rgba(245, 158, 11, 0.42)",
        bezelBot: "rgba(236, 232, 223, 0.14)",
        bezelTopRgb: [245, 158, 11],
        bezelBotRgb: [236, 232, 223],
        hairline: "rgba(245, 158, 11, 0.22)",
        hairlineSoft: "rgba(255, 255, 255, 0.10)",
        tick: "rgba(245, 158, 11, 0.48)",
        tickMinor: "rgba(236, 232, 223, 0.24)",
        textPrimary: "#ece8df",
        textMuted: "rgba(236, 232, 223, 0.64)",
        amberRgb: [245, 158, 11],
        amberWire: "rgba(245, 158, 11, 0.52)",
        cyanRgb: [0, 180, 204],
        cyanWire: "rgba(56, 189, 248, 0.52)",
        uvRgb: [185, 72, 255],
        mintRgb: [94, 227, 155],
        eclipseHex: "#00b4cc",
        lockHex: "#5ee39b",
        fluxHex: "#f59e0b",
        fluxRgb: [245, 158, 11],
        sandSparse: [108, 99, 86],
        sandMid: [216, 204, 184],
        sandCrest: [250, 244, 230],
        sandShadowRgb: [4, 5, 8],
        sandStateMix: 0.22,
        spindle: "rgba(245, 158, 11, 0.26)"
      };

      const LIGHT_PALETTE = {
        isLight: true,
        bgOuter: "#f4f1ea",
        bgWell: "#e6dfd0",
        plateDisc: [224, 215, 196],
        plateDiscEdge: [204, 193, 170],
        plateAlpha: 0.86,
        bezelBase: [188, 177, 156],
        bezelTop: "rgba(28, 25, 23, 0.42)",
        bezelBot: "rgba(28, 25, 23, 0.20)",
        bezelTopRgb: [28, 25, 23],
        bezelBotRgb: [28, 25, 23],
        hairline: "rgba(28, 25, 23, 0.20)",
        hairlineSoft: "rgba(28, 25, 23, 0.12)",
        tick: "rgba(194, 97, 12, 0.58)",
        tickMinor: "rgba(28, 25, 23, 0.26)",
        textPrimary: "#1c1917",
        textMuted: "rgba(28, 25, 23, 0.66)",
        amberRgb: [194, 97, 12],
        amberWire: "rgba(194, 97, 12, 0.58)",
        cyanRgb: [3, 105, 161],
        cyanWire: "rgba(3, 105, 161, 0.58)",
        uvRgb: [109, 40, 217],
        mintRgb: [4, 120, 87],
        eclipseHex: "#0369a1",
        lockHex: "#047857",
        fluxHex: "#c2610c",
        fluxRgb: [194, 97, 12],
        sandSparse: [120, 113, 108],
        sandMid: [48, 43, 40],
        sandCrest: [12, 10, 9],
        sandShadowRgb: [148, 138, 122],
        sandStateMix: 0.24,
        spindle: "rgba(28, 25, 23, 0.24)"
      };

      const ORIGINAL_PALETTE = {
        isLight: false,
        bgOuter: "#060405",
        bgWell: "#12090a",
        plateDisc: [18, 9, 10],
        plateDiscEdge: [9, 5, 6],
        plateAlpha: 0.85,
        bezelBase: [30, 16, 14],
        bezelTop: "rgba(240, 135, 36, 0.46)",
        bezelBot: "rgba(247, 237, 226, 0.14)",
        bezelTopRgb: [240, 135, 36],
        bezelBotRgb: [247, 237, 226],
        hairline: "rgba(240, 135, 36, 0.30)",
        hairlineSoft: "rgba(247, 237, 226, 0.10)",
        tick: "rgba(240, 135, 36, 0.54)",
        tickMinor: "rgba(185, 147, 114, 0.30)",
        textPrimary: "#f7ede2",
        textMuted: "rgba(185, 147, 114, 0.80)",
        amberRgb: [240, 135, 36],
        amberWire: "rgba(240, 135, 36, 0.54)",
        cyanRgb: [227, 28, 24],
        cyanWire: "rgba(227, 28, 24, 0.48)",
        uvRgb: [227, 28, 24],
        mintRgb: [94, 227, 155],
        eclipseHex: "#e31c18",
        lockHex: "#5ee39b",
        fluxHex: "#f08724",
        fluxRgb: [240, 135, 36],
        sandSparse: [116, 86, 68],
        sandMid: [218, 190, 158],
        sandCrest: [247, 237, 226],
        sandShadowRgb: [6, 4, 5],
        sandStateMix: 0.24,
        spindle: "rgba(240, 135, 36, 0.28)"
      };

      const MODERN_PALETTE = {
        isLight: false,
        bgOuter: "#09090b",
        bgWell: "#18181b",
        plateDisc: [24, 24, 27],
        plateDiscEdge: [12, 12, 14],
        plateAlpha: 0.84,
        bezelBase: [32, 32, 38],
        bezelTop: "rgba(213, 180, 101, 0.42)",
        bezelBot: "rgba(244, 244, 245, 0.14)",
        bezelTopRgb: [213, 180, 101],
        bezelBotRgb: [244, 244, 245],
        hairline: "rgba(213, 180, 101, 0.28)",
        hairlineSoft: "rgba(255, 255, 255, 0.10)",
        tick: "rgba(213, 180, 101, 0.50)",
        tickMinor: "rgba(161, 161, 170, 0.28)",
        textPrimary: "#f4f4f5",
        textMuted: "rgba(161, 161, 170, 0.78)",
        amberRgb: [213, 180, 101],
        amberWire: "rgba(213, 180, 101, 0.52)",
        cyanRgb: [107, 124, 255],
        cyanWire: "rgba(107, 124, 255, 0.54)",
        uvRgb: [107, 124, 255],
        mintRgb: [94, 227, 155],
        eclipseHex: "#6b7cff",
        lockHex: "#5ee39b",
        fluxHex: "#d5b465",
        fluxRgb: [213, 180, 101],
        sandSparse: [100, 100, 110],
        sandMid: [204, 204, 212],
        sandCrest: [244, 244, 245],
        sandShadowRgb: [9, 9, 11],
        sandStateMix: 0.22,
        spindle: "rgba(213, 180, 101, 0.26)"
      };

      const MONO_PALETTE = {
        isLight: false,
        bgOuter: "#0a0a0a",
        bgWell: "#171717",
        plateDisc: [23, 23, 23],
        plateDiscEdge: [12, 12, 12],
        plateAlpha: 0.86,
        bezelBase: [32, 32, 32],
        bezelTop: "rgba(233, 233, 233, 0.36)",
        bezelBot: "rgba(154, 154, 154, 0.16)",
        bezelTopRgb: [233, 233, 233],
        bezelBotRgb: [154, 154, 154],
        hairline: "rgba(233, 233, 233, 0.24)",
        hairlineSoft: "rgba(255, 255, 255, 0.14)",
        tick: "rgba(233, 233, 233, 0.50)",
        tickMinor: "rgba(138, 138, 138, 0.30)",
        textPrimary: "#e9e9e9",
        textMuted: "rgba(138, 138, 138, 0.84)",
        amberRgb: [233, 233, 233],
        amberWire: "rgba(233, 233, 233, 0.50)",
        cyanRgb: [154, 154, 154],
        cyanWire: "rgba(154, 154, 154, 0.52)",
        uvRgb: [184, 184, 184],
        mintRgb: [212, 212, 212],
        eclipseHex: "#9a9a9a",
        lockHex: "#e9e9e9",
        fluxHex: "#d4d4d4",
        fluxRgb: [212, 212, 212],
        sandSparse: [92, 92, 92],
        sandMid: [184, 184, 184],
        sandCrest: [233, 233, 233],
        sandShadowRgb: [10, 10, 10],
        sandStateMix: 0.14,
        spindle: "rgba(233, 233, 233, 0.24)"
      };

      const THEME_PALETTES = {
        helios: DARK_PALETTE,
        original: ORIGINAL_PALETTE,
        modern: MODERN_PALETTE,
        mono: MONO_PALETTE
      };

      function detectLightTheme() {
        const root = document.documentElement;
        if (root.classList.contains("light")) return true;
        if (root.classList.contains("dark")) return false;
        const cs = getComputedStyle(root);
        const bg = cs.getPropertyValue("--background").trim();
        if (bg.startsWith("#") && bg.length >= 7) {
          const r = parseInt(bg.slice(1, 3), 16);
          const g = parseInt(bg.slice(3, 5), 16);
          const b = parseInt(bg.slice(5, 7), 16);
          if (!Number.isNaN(r + g + b)) {
            return (0.299 * r + 0.587 * g + 0.114 * b) > 155;
          }
        }
        return false;
      }

      function resolveThemePalette() {
        if (detectLightTheme()) return LIGHT_PALETTE;
        const theme = String(
          (document.documentElement && document.documentElement.dataset && document.documentElement.dataset.theme) || "helios"
        ).toLowerCase();
        return THEME_PALETTES[theme] || DARK_PALETTE;
      }

      function mixRgb(a, b, t) {
        return [
          Math.round(a[0] + (b[0] - a[0]) * t),
          Math.round(a[1] + (b[1] - a[1]) * t),
          Math.round(a[2] + (b[2] - a[2]) * t)
        ];
      }

      function rgbStr(c, alpha) {
        return `rgba(${c[0]},${c[1]},${c[2]},${alpha})`;
      }

      function packU32A(r, g, b, a) {
        return ((a & 255) << 24) | ((b & 255) << 16) | ((g & 255) << 8) | (r & 255);
      }

      // ---------- DOM & Pre-Allocated Buffers ----------
      const canvas = document.getElementById("stage");
      const btnPlay = document.getElementById("btn-play");
      const btnHarmonic = document.getElementById("btn-harmonic");
      const btnView = document.getElementById("btn-view");
      const btnOverlay = document.getElementById("btn-overlay");
      const btnDetent = document.getElementById("btn-detent");
      const btnScatter = document.getElementById("btn-scatter");
      const btnTone = document.getElementById("btn-tone");
      const driveSlider = document.getElementById("drive-slider");
      const driveReadout = document.getElementById("drive-readout");

      const reducedMotion = Boolean(
        window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches
      );

      const LIGHT_KEY = norm3([-0.55, 0.72, 0.42]);
      const LIGHT_RIM = norm3([0.65, -0.35, -0.66]);
      const MONO_FONT = '12px ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Hiragino Kaku Gothic ProN", "Hiragino Sans", "Yu Gothic UI", "Meiryo", "Noto Sans JP", monospace';
      const STATE_LABELS_JA = {
        "COUNTER-FLUX": "逆相磁束",
        "STELLA LOCK": "星形同期",
        "HEX ECLIPSE": "六角蝕"
      };

      const sim = {
        theta: 0,
        wavePhase: 0.4,
        breathPhase: 0.4,
        toneDrift: 0,
        playing: !reducedMotion,
        harmonicIdx: 0,
        viewIdx: 0,
        chordOverlay: true,
        detent: true,
        driveTarget: 1.0,
        driveSmooth: 1.0,
        yaw: 0.42,
        yawTarget: 0.42,
        pitch: VIEW_PRESETS[0].pitch,
        pitchTarget: VIEW_PRESETS[0].pitch,
        camDist: VIEW_PRESETS[0].camDist,
        camDistTarget: VIEW_PRESETS[0].camDist,
        nodalLockPct: 0,
        lockDisplay: 0,
        lockRate: 0,
        prevLockRaw: 0,
        maxRidgeY: 0,
        maxHopY: 0,
        prevTwistState: "",
        nr05Flash: 0,
        nr05Kind: 1,
        toneEnabled: false
      };

      const fieldGrid = createFieldGrid();
      const grains = createGrainSystem(N_GRAINS, GRAIN_SEED);
      let scatterSeed = GRAIN_SEED + 1;

      const splitCache = {
        theta: NaN,
        csg: null,
        slice: null,
        subFrags: [],
        supraFrags: [],
        subSeams: [],
        supraSeams: [],
        subWiresA: [],
        supraWiresA: [],
        subWiresB: [],
        supraWiresB: [],
        scaledFacesA: [],
        scaledFacesB: []
      };

      buildSplitCache(sim.theta, splitCache);
      let latestCsg = splitCache.csg;
      let latestState = getTwistState(sim.theta);
      sim.prevTwistState = latestState.state;
      sim.nr05Flash = 0;
      sim.nr05Kind = 1;
      buildFieldGrid(sim.theta, latestCsg.coreVolPct, sim.harmonicIdx, fieldGrid);
      let waveGridVersion = -1;

      function stepNR05StateFlash(simObj, nextStateStr, dt, isReducedMotion) {
        if (nextStateStr !== simObj.prevTwistState) {
          simObj.prevTwistState = nextStateStr;
          if (!isReducedMotion && nextStateStr === "STELLA LOCK") {
            simObj.nr05Flash = 1.0;
            simObj.nr05Kind = 1;
          } else if (!isReducedMotion && nextStateStr === "HEX ECLIPSE") {
            simObj.nr05Flash = 1.0;
            simObj.nr05Kind = -1;
          }
        } else {
          simObj.nr05Flash = Math.max(0, simObj.nr05Flash - dt / 0.16);
        }
      }

      // Scratch camera & projection pools (zero alloc in steady-state rAF)
      const camScratch = {
        pos: [0, 0, 0],
        forward: [0, 0, 0],
        right: [0, 0, 0],
        up: [0, 0, 0]
      };
      const projX = new Float64Array(24);
      const projY = new Float64Array(24);
      const bezTopX = new Float64Array(BEZEL_SEGMENTS + 1);
      const bezTopY = new Float64Array(BEZEL_SEGMENTS + 1);
      const bezBotX = new Float64Array(BEZEL_SEGMENTS + 1);
      const bezBotY = new Float64Array(BEZEL_SEGMENTS + 1);
      const fragOrder = Array.from({ length: 64 }, () => ({ idx: 0, vz: 0 }));
      const seamFrontBuf = Array.from({ length: 24 }, () => ({ ax: 0, ay: 0, bx: 0, by: 0 }));
      const seamBackBuf = Array.from({ length: 24 }, () => ({ ax: 0, ay: 0, bx: 0, by: 0 }));

      // Offscreen 3D sand z-buffer canvas
      const sand3dCanvas = document.createElement("canvas");
      const sand3dCtx = sand3dCanvas.getContext("2d", { alpha: true });
      let sandW = 0;
      let sandH = 0;
      let sandImg = null;
      let sandU32 = null;
      let sandZBuf = null;
      let sandShadowU32 = 0;

      // 8 directional shade levels (incl. silica crest highlight bin 7) x 16 density levels per state
      const sandLuts3D = {
        lock: new Uint32Array(128),
        eclipse: new Uint32Array(128),
        flux: new Uint32Array(128)
      };

      function getSandLutLuminance(shadeIdx, dBin) {
        const activeLut = latestState && latestState.state === "STELLA LOCK"
          ? sandLuts3D.lock
          : latestState && latestState.state === "HEX ECLIPSE"
            ? sandLuts3D.eclipse
            : sandLuts3D.flux;
        const s = Math.max(0, Math.min(7, shadeIdx | 0));
        const d = Math.max(0, Math.min(15, dBin | 0));
        const col = activeLut[(s << 4) | d];
        const r = (col & 255) / 255;
        const g = ((col >>> 8) & 255) / 255;
        const b = ((col >>> 16) & 255) / 255;
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
      }

      const TONE_BASE_GAIN = 0.036; // Halved from 0.072 (-6 dB) for ambient background presence
      let audioCtx = null;
      let toneOscFund = null;
      let toneOscSub = null;
      let toneOscHarm = null;
      let toneNoiseSrc = null;
      let toneFundGain = null;
      let toneSubGain = null;
      let toneHarmGain = null;
      let toneAirFilter = null;
      let toneAirGain = null;
      let toneFilter = null;
      let toneMasterGain = null;
      let toneResting = true;
      let toneSilentSince = -1;

      const toneParamsScratch = {
        fundHz: BASE_TONE_HZ,
        subHz: BASE_TONE_HZ,
        harmHz: BASE_TONE_HZ * 1.5,
        filterHz: BASE_TONE_HZ * 2.55,
        harmLevel: 0.165,
        airHz: BASE_TONE_HZ * 1.95,
        airLevel: 0.028,
        targetGain: 0.0
      };

      function computeToneParams(simState, twistState, csgState, isHidden, out) {
        const dst = out || toneParamsScratch;
        const mode = HARMONICS[simState.harmonicIdx] || HARMONICS[0];
        const f = BASE_TONE_HZ * mode.mult;
        const t = simState.toneDrift || 0;
        const b = simState.breathPhase || 0;

        // Incommensurate slow modulators (~38.0s, ~17.3s, ~11.1s, ~27.7s) — non-repeating organic drift
        const w1 = Math.sin(b);
        const w2 = Math.sin(t * 0.363 + 1.1);
        const w3 = Math.sin(t * 0.566 + 2.4);
        const w4 = Math.sin(t * 0.227 + 4.0);

        const lock = twistState ? twistState.lockStrength : 0;
        const corePct = csgState ? csgState.coreVolPct : 75;
        const coreNorm = Math.max(0, Math.min(1, (corePct - 50) / 50));
        const nodalNorm = Math.max(0, Math.min(1, (simState.lockDisplay || 0) / 100));

        // Subtle thermal micro-pitch wander (<= +-0.18%, ~+-3.1 cents)
        const pitchWander = 0.0011 * w1 + 0.0007 * w3;
        dst.fundHz = f * (1 + pitchWander);

        // Sympathetic plate doublet slow acoustic beating (~0.21-0.55 Hz, tightening near STELLA LOCK)
        const beatHz = (0.14 + 0.24 * (1 - lock)) * (1 + 0.28 * w2 + 0.16 * w4);
        dst.subHz = dst.fundHz + beatHz;

        // Warm 5th overtone & gentle lowpass timbral breathing
        const detuneHz = (0.22 + 0.48 * (1 - lock)) * (0.75 + 0.25 * w4);
        dst.harmHz = f * 1.5 * (1 + 0.6 * pitchWander) + detuneHz;
        const filterMod = 1 + 0.12 * w2 + 0.06 * w1 + 0.08 * (coreNorm - 0.5) - 0.06 * nodalNorm;
        dst.filterHz = f * 2.55 * filterMod;
        dst.harmLevel = 0.165 + 0.035 * (0.6 * w4 + 0.4 * (1 - lock));

        // Subtle band-limited resonant plate/sand air bed (quiets slightly as grains lock to nodal lines)
        dst.airHz = f * (1.95 + 0.22 * w3 + 0.15 * (1 - nodalNorm));
        dst.airLevel = 0.024 + 0.010 * (0.5 + 0.5 * w1) + 0.008 * (1 - nodalNorm);

        const active = !isHidden && simState.toneEnabled && simState.playing && simState.driveSmooth > 0.001;
        if (active) {
          const loudnessTrim = 1 / Math.pow(mode.mult, 0.25);
          const driveEnv = Math.min(1.15, 0.35 + 0.65 * Math.min(1, simState.driveSmooth));
          const ampVariance = 1 + 0.050 * w1 + 0.025 * w2;
          dst.targetGain = TONE_BASE_GAIN * loudnessTrim * driveEnv * ampVariance;
        } else {
          dst.targetGain = 0.0;
        }
        return dst;
      }

      // Export pure kernels immediately for headless verification harnesses
      if (typeof globalThis !== "undefined") {
        globalThis.__MERKABA_KERNEL__ = {
          BASE_A, BASE_B, FACES_A, FACES_B, TETRA_VOLUME, SLICE_R, MERK_TO_PLATE,
          computeMerkabaCSG, computeSlicePolys, getTwistState, stepSimulation
        };
        globalThis.__CHLADNI_KERNEL__ = {
          D_CHORD, KAPPA_BASE, DELTA_PHASE, HARMONICS, PLATE_R, N_GRAINS,
          MERK_TO_PLATE, VIEW_PRESETS, TONE_BASE_GAIN,
          evalChladniField,
          buildFieldGrid,
          createFieldGrid,
          createGrainSystem,
          stepGrains,
          measureNodalLock,
          stepNR05StateFlash,
          getSandLutLuminance,
          computeToneParams,
          computeSand3DStats: () => computeSand3DStats(grains, fieldGrid, sim),
          getSnapshot: () => ({
            theta: sim.theta,
            relDeg: latestState.relDeg,
            state: latestState.state,
            stateLabel: STATE_LABELS_JA[latestState.state] || latestState.state,
            coreVolPct: latestCsg.coreVolPct,
            seamCount: latestCsg.seams.length,
            harmonicLabel: HARMONICS[sim.harmonicIdx].label,
            nodalLockPct: sim.nodalLockPct,
            playing: sim.playing,
            driveSmooth: sim.driveSmooth,
            viewLabel: VIEW_PRESETS[sim.viewIdx].label,
            pitchDeg: +((sim.pitch * 180) / Math.PI).toFixed(2),
            camDist: +sim.camDist.toFixed(3),
            maxRidgeY: sim.maxRidgeY,
            maxHopY: sim.maxHopY,
            nr05Flash: sim.nr05Flash,
            nr05Kind: sim.nr05Kind,
            toneEnabled: sim.toneEnabled,
            toneActiveCtx: Boolean(audioCtx),
            toneTargetGain: computeToneParams(sim, latestState, latestCsg, typeof document !== "undefined" && Boolean(document.hidden)).targetGain
          })
        };
      }

      if (!canvas || !canvas.getContext) return;
      const ctx = canvas.getContext("2d", { alpha: false });
      const bgCanvas = document.createElement("canvas");
      const bgCtx = bgCanvas.getContext("2d");

      let palette = resolveThemePalette();
      let width = 680;
      let height = 352;
      let dpr = Math.min(window.devicePixelRatio || 1, 2);
      let dragging = false;
      let dragX = 0;
      let dragY = 0;
      let lastTime = 0;
      let rafId = 0;
      let loopActive = false;

      function bakeSandLuts() {
        const shadeGain = [0.46, 0.64, 0.80, 0.96, 1.10, 1.24, 1.38, 1.56];
        const specTint = palette.isLight ? [255, 248, 225] : [255, 236, 188];
        const buildLut = (dst, accentRgb) => {
          for (let s = 0; s < 8; s++) {
            const gain = shadeGain[s];
            const row = s << 4;
            dst[row] = 0;
            for (let d = 1; d < 16; d++) {
              const u = Math.min(1, (d - 1) / 10);
              const base = u < 0.45
                ? mixRgb(palette.sandSparse, palette.sandMid, u / 0.45)
                : mixRgb(palette.sandMid, palette.sandCrest, (u - 0.45) / 0.55);
              let tinted = mixRgb(base, accentRgb, palette.sandStateMix * (0.40 + 0.60 * u));
              if (s >= 6 && d >= 5) {
                const crestSpec = ((s - 5) * 0.5) * Math.pow((d - 4) / 11, 1.2);
                tinted = mixRgb(tinted, specTint, crestSpec);
              }
              const r = Math.min(255, Math.max(0, Math.round(tinted[0] * gain)));
              const g = Math.min(255, Math.max(0, Math.round(tinted[1] * gain)));
              const b = Math.min(255, Math.max(0, Math.round(tinted[2] * gain)));
              dst[row | d] = packU32A(r, g, b, 255);
            }
          }
        };
        buildLut(sandLuts3D.lock, palette.mintRgb);
        buildLut(sandLuts3D.eclipse, palette.cyanRgb);
        buildLut(sandLuts3D.flux, palette.fluxRgb);
        sandShadowU32 = packU32A(
          palette.sandShadowRgb[0],
          palette.sandShadowRgb[1],
          palette.sandShadowRgb[2],
          palette.isLight ? 140 : 190
        );
      }

      function computeLayout() {
        const isWide = width >= 560;
        if (isWide) {
          const rightW = Math.round(width * 0.24);
          const stageW = width - rightW;
          const focal = Math.min(stageW * 0.86, height * 1.24);
          return {
            isWide: true,
            stageW,
            rightX: stageW,
            rightW,
            stageCx: stageW * 0.5,
            stageCy: height * 0.52,
            focal
          };
        }
        const focal = Math.min(width * 0.84, height * 1.18);
        return {
          isWide: false,
          stageW: width,
          rightX: 0,
          rightW: 0,
          stageCx: width * 0.5,
          stageCy: height * 0.49,
          focal
        };
      }

      function ensureSandBuffer(stageW, stageH) {
        const nw = Math.max(120, Math.min(SAND_MAX_W, Math.round(stageW)));
        const nh = Math.max(120, Math.min(SAND_MAX_H, Math.round(stageH)));
        if (nw !== sandW || nh !== sandH) {
          sandW = nw;
          sandH = nh;
          sand3dCanvas.width = sandW;
          sand3dCanvas.height = sandH;
          sandImg = sand3dCtx.createImageData(sandW, sandH);
          sandU32 = new Uint32Array(sandImg.data.buffer);
          sandZBuf = new Uint16Array(sandW * sandH);
        }
      }

      function bakeBackground() {
        bgCanvas.width = Math.max(1, Math.round(width * dpr));
        bgCanvas.height = Math.max(1, Math.round(height * dpr));
        bgCtx.setTransform(dpr, 0, 0, dpr, 0, 0);

        bgCtx.fillStyle = palette.bgOuter;
        bgCtx.fillRect(0, 0, width, height);

        const lay = computeLayout();
        const grad = bgCtx.createRadialGradient(
          lay.stageCx, lay.stageCy, 10,
          lay.stageCx, lay.stageCy, Math.max(lay.stageW, height) * 0.62
        );
        grad.addColorStop(0, palette.bgWell);
        grad.addColorStop(1, palette.bgOuter);
        bgCtx.fillStyle = grad;
        bgCtx.fillRect(0, 0, width, height);

        // Right spine divider
        if (lay.isWide) {
          bgCtx.strokeStyle = palette.hairlineSoft;
          bgCtx.lineWidth = 1;
          const sx = lay.rightX + 0.5;
          bgCtx.beginPath();
          bgCtx.moveTo(sx, 12);
          bgCtx.lineTo(sx, height - 12);
          bgCtx.stroke();
        }

        // Corner fiducial ticks
        bgCtx.strokeStyle = palette.hairline;
        bgCtx.lineWidth = 1;
        const pad = 10;
        const tk = 8;
        bgCtx.beginPath();
        bgCtx.moveTo(pad, pad + tk); bgCtx.lineTo(pad, pad); bgCtx.lineTo(pad + tk, pad);
        bgCtx.moveTo(width - pad - tk, pad); bgCtx.lineTo(width - pad, pad); bgCtx.lineTo(width - pad, pad + tk);
        bgCtx.moveTo(pad, height - pad - tk); bgCtx.lineTo(pad, height - pad); bgCtx.lineTo(pad + tk, height - pad);
        bgCtx.moveTo(width - pad - tk, height - pad); bgCtx.lineTo(width - pad, height - pad); bgCtx.lineTo(width - pad, height - pad - tk);
        bgCtx.stroke();
      }

      function settleGrainsDeterministic(steps, stepDt) {
        if (splitCache.theta !== sim.theta) buildSplitCache(sim.theta, splitCache);
        latestCsg = splitCache.csg;
        latestState = getTwistState(sim.theta);
        buildFieldGrid(sim.theta, latestCsg.coreVolPct, sim.harmonicIdx, fieldGrid);
        let pct = 0;
        for (let i = 0; i < steps; i++) {
          pct = stepGrains(grains, fieldGrid, stepDt, sim.wavePhase + i * 0.03);
        }
        sim.nodalLockPct = pct;
        sim.lockDisplay = pct;
        sim.prevLockRaw = pct;
        sim.lockRate = 0;
      }

      function resize() {
        const parentRect = canvas.parentElement ? canvas.parentElement.getBoundingClientRect() : null;
        const rect = canvas.getBoundingClientRect();
        const measuredW = rect.width || canvas.clientWidth || (parentRect ? parentRect.width : 0) || 680;
        const measuredH = rect.height || canvas.clientHeight || (parentRect ? parentRect.height : 0) || 220;
        width = Math.max(260, Math.round(measuredW));
        height = Math.max(220, Math.round(measuredH));
        dpr = Math.min(window.devicePixelRatio || 1, 2);
        canvas.width = Math.round(width * dpr);
        canvas.height = Math.round(height * dpr);
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        const lay = computeLayout();
        ensureSandBuffer(lay.stageW, height);
        bakeBackground();
        draw();
        requestTick();
      }

      // ---------- 3D Camera & Projection (Zero-Alloc) ----------
      function buildCamera(yaw, pitch, dist) {
        const cy = Math.cos(yaw), sy = Math.sin(yaw);
        const cp = Math.cos(pitch), sp = Math.sin(pitch);
        const px = dist * cp * sy;
        const py = dist * sp;
        const pz = dist * cp * cy;
        camScratch.pos[0] = px;
        camScratch.pos[1] = py;
        camScratch.pos[2] = pz;

        const invL = 1 / (Math.sqrt(px * px + py * py + pz * pz) || 1);
        const fx = -px * invL, fy = -py * invL, fz = -pz * invL;
        camScratch.forward[0] = fx;
        camScratch.forward[1] = fy;
        camScratch.forward[2] = fz;

        // right = normalize(forward x [0, 1, 0]) = normalize(-fz, 0, fx)
        let rx = -fz, rz = fx;
        const rLen = Math.sqrt(rx * rx + rz * rz) || 1;
        rx /= rLen;
        rz /= rLen;
        camScratch.right[0] = rx;
        camScratch.right[1] = 0;
        camScratch.right[2] = rz;

        // up = right x forward
        camScratch.up[0] = -rz * fy;
        camScratch.up[1] = rz * fx - rx * fz;
        camScratch.up[2] = rx * fy;
        return camScratch;
      }

      function updateWaveGridCache() {
        if (waveGridVersion === fieldGrid.version) return;
        const gn = fieldGrid.n;
        const gn1 = gn - 1;
        const gn2 = gn - 2;
        const scale = 0.5 * gn1;
        const gU = fieldGrid.u;
        for (let i = 0; i < WAVE_NODE_COUNT; i++) {
          let fx = (waveNodeX[i] + 1) * scale;
          let fz = (waveNodeZ[i] + 1) * scale;
          if (fx < 0) fx = 0; else if (fx > gn1) fx = gn1;
          if (fz < 0) fz = 0; else if (fz > gn1) fz = gn1;
          let ix = fx | 0;
          let iz = fz | 0;
          if (ix > gn2) ix = gn2;
          if (iz > gn2) iz = gn2;
          const tx = fx - ix;
          const tz = fz - iz;
          const r0 = iz * gn + ix;
          const r1 = r0 + gn;
          const u0 = gU[r0] + (gU[r0 + 1] - gU[r0]) * tx;
          const u1 = gU[r1] + (gU[r1 + 1] - gU[r1]) * tx;
          waveNodeU[i] = u0 + (u1 - u0) * tz;
        }
        waveGridVersion = fieldGrid.version;
      }

      // ---------- Helios Widgets: LB-04 Carrier & GM-05 Lissajous ----------
      function drawLB04Carrier(x0, x1, y, amp, phase, energy) {
        const w = x1 - x0;
        if (w < 12) return;
        ctx.strokeStyle = palette.hairlineSoft;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(x0, y);
        ctx.lineTo(x1, y);
        ctx.stroke();

        ctx.strokeStyle = palette.eclipseHex;
        ctx.lineWidth = 1.25;
        ctx.beginPath();
        const segs = 32;
        const a = amp * (0.28 + 0.72 * Math.max(0, Math.min(1, energy)));
        for (let i = 0; i <= segs; i++) {
          const u = i / segs;
          const px = x0 + u * w;
          const env = Math.sin(u * Math.PI);
          const py = y + a * env * (Math.sin(u * Math.PI * 4) * Math.sin(phase) + 0.45 * Math.sin(u * Math.PI * 9) * Math.cos(phase * 0.7));
          if (i === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        }
        ctx.stroke();
      }

      function drawGM05Lissajous(cx, cy, r, deltaRad, strokeHex) {
        ctx.strokeStyle = palette.hairline;
        ctx.lineWidth = 1;
        ctx.strokeRect(cx - r, cy - r, r * 2, r * 2);

        ctx.strokeStyle = palette.hairlineSoft;
        ctx.beginPath();
        ctx.moveTo(cx - r, cy);
        ctx.lineTo(cx + r, cy);
        ctx.moveTo(cx, cy - r);
        ctx.lineTo(cx, cy + r);
        ctx.stroke();

        ctx.beginPath();
        const segs = 72;
        const sr = r * 0.80;
        for (let i = 0; i <= segs; i++) {
          const t = (i / segs) * Math.PI * 2;
          const px = cx + sr * Math.sin(3 * t + deltaRad);
          const py = cy - sr * Math.sin(3 * t);
          if (i === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        }
        ctx.strokeStyle = strokeHex;
        ctx.lineWidth = 1.4;
        ctx.stroke();
      }

      // ---------- 3D Merkaba Half Renderer (Sub-Plate or Supra-Plate) ----------
      function drawMerkabaHalf(frags, wiresA, wiresB, seams, isFarSide, cam, cx, cy, focal, stateInfo, seamRgb) {
        const px0 = cam.pos[0], py0 = cam.pos[1], pz0 = cam.pos[2];
        const fx0 = cam.forward[0], fy0 = cam.forward[1], fz0 = cam.forward[2];
        const rx0 = cam.right[0], ry0 = cam.right[1], rz0 = cam.right[2];
        const ux0 = cam.up[0], uy0 = cam.up[1], uz0 = cam.up[2];
        const farScale = isFarSide ? 0.42 : 1.0;

        // Coaxial vertical spindle segment for each half
        const spY0 = isFarSide ? (py0 >= 0 ? -1.04 : 0) : (py0 >= 0 ? 0 : -1.04);
        const spY1 = isFarSide ? (py0 >= 0 ? 0 : 1.04) : (py0 >= 0 ? 1.04 : 0);
        {
          const d0x = -px0, d0y = spY0 - py0, d0z = -pz0;
          const iz0 = focal / Math.max(0.25, d0x * fx0 + d0y * fy0 + d0z * fz0);
          const ax = cx + (d0x * rx0 + d0y * ry0 + d0z * rz0) * iz0;
          const ay = cy - (d0x * ux0 + d0y * uy0 + d0z * uz0) * iz0;

          const d1x = -px0, d1y = spY1 - py0, d1z = -pz0;
          const iz1 = focal / Math.max(0.25, d1x * fx0 + d1y * fy0 + d1z * fz0);
          const bx = cx + (d1x * rx0 + d1y * ry0 + d1z * rz0) * iz1;
          const by = cy - (d1x * ux0 + d1y * uy0 + d1z * uz0) * iz1;

          ctx.strokeStyle = palette.spindle;
          ctx.globalAlpha = farScale;
          ctx.lineWidth = 1;
          ctx.setLineDash([2, 4]);
          ctx.beginPath();
          ctx.moveTo(ax, ay);
          ctx.lineTo(bx, by);
          ctx.stroke();
          ctx.setLineDash([]);
          ctx.globalAlpha = 1;
        }

        // Depth-sort fragments using pre-allocated pool
        const fCount = frags.length;
        for (let i = 0; i < fCount; i++) {
          const c = frags[i].centroid;
          const slot = fragOrder[i];
          slot.idx = i;
          slot.vz = (c[0] - px0) * fx0 + (c[1] - py0) * fy0 + (c[2] - pz0) * fz0;
        }
        // Simple insertion sort (fCount <= 36 -> zero allocation & faster than Array.sort)
        for (let i = 1; i < fCount; i++) {
          const keyIdx = fragOrder[i].idx;
          const keyVz = fragOrder[i].vz;
          let j = i - 1;
          while (j >= 0 && fragOrder[j].vz < keyVz) {
            fragOrder[j + 1].idx = fragOrder[j].idx;
            fragOrder[j + 1].vz = fragOrder[j].vz;
            j--;
          }
          fragOrder[j + 1].idx = keyIdx;
          fragOrder[j + 1].vz = keyVz;
        }

        const lkX = LIGHT_KEY[0], lkY = LIGHT_KEY[1], lkZ = LIGHT_KEY[2];
        const lrX = LIGHT_RIM[0], lrY = LIGHT_RIM[1], lrZ = LIGHT_RIM[2];

        for (let i = 0; i < fCount; i++) {
          const frag = frags[fragOrder[i].idx];
          const verts = frag.verts;
          const vLen = verts.length;
          for (let v = 0; v < vLen; v++) {
            const p = verts[v];
            const dx = p[0] - px0, dy = p[1] - py0, dz = p[2] - pz0;
            const iz = focal / Math.max(0.25, dx * fx0 + dy * fy0 + dz * fz0);
            projX[v] = cx + (dx * rx0 + dy * ry0 + dz * rz0) * iz;
            projY[v] = cy - (dx * ux0 + dy * uy0 + dz * uz0) * iz;
          }

          const c = frag.centroid;
          const vx = px0 - c[0], vy = py0 - c[1], vz = pz0 - c[2];
          const vInv = 1 / (Math.sqrt(vx * vx + vy * vy + vz * vz) || 1);
          const n = frag.n;
          const facing = (n[0] * vx + n[1] * vy + n[2] * vz) * vInv;
          const absFacing = facing < 0 ? -facing : facing;
          const lDot = Math.max(0, n[0] * lkX + n[1] * lkY + n[2] * lkZ);
          const bDot = Math.max(0, -(n[0] * lkX + n[1] * lkY + n[2] * lkZ));
          const rDot = Math.pow(1 - absFacing, 2.2) * Math.max(0.25, (n[0] * lrX + n[1] * lrY + n[2] * lrZ) * 0.5 + 0.5);
          const key = facing >= 0 ? lDot : bDot * 0.55;

          const baseRgb = frag.owner > 0 ? palette.amberRgb : palette.cyanRgb;
          const shade = 0.60 + 0.52 * key + 0.28 * rDot;
          const lr = Math.min(255, Math.round(baseRgb[0] * shade));
          const lg = Math.min(255, Math.round(baseRgb[1] * shade));
          const lb = Math.min(255, Math.round(baseRgb[2] * shade));

          ctx.beginPath();
          ctx.moveTo(projX[0], projY[0]);
          for (let v = 1; v < vLen; v++) ctx.lineTo(projX[v], projY[v]);
          ctx.closePath();

          if (frag.isCore) {
            const m = 0.44 + 0.16 * stateInfo.lockStrength;
            const cr = Math.round(lr + (seamRgb[0] - lr) * m);
            const cg = Math.round(lg + (seamRgb[1] - lg) * m);
            const cb = Math.round(lb + (seamRgb[2] - lb) * m);
            const alpha = (facing >= 0 ? 0.28 : 0.18) * farScale;
            ctx.fillStyle = `rgba(${cr},${cg},${cb},${alpha})`;
          } else {
            const alpha = (facing >= 0
              ? 0.14 + 0.08 * (1 - absFacing) + 0.04 * key
              : 0.10 + 0.05 * (1 - absFacing)) * farScale;
            ctx.fillStyle = `rgba(${lr},${lg},${lb},${Math.min(0.24, alpha)})`;
          }
          ctx.fill();
        }

        // Split wireframe edges
        const drawWireList = (list, color) => {
          if (list.length === 0) return;
          ctx.strokeStyle = color;
          ctx.globalAlpha = farScale;
          ctx.lineWidth = isFarSide ? 0.8 : 1.0;
          ctx.beginPath();
          for (let i = 0; i < list.length; i++) {
            const seg = list[i];
            const a = seg.a, b = seg.b;
            const dax = a[0] - px0, day = a[1] - py0, daz = a[2] - pz0;
            const iza = focal / Math.max(0.25, dax * fx0 + day * fy0 + daz * fz0);
            const dbx = b[0] - px0, dby = b[1] - py0, dbz = b[2] - pz0;
            const izb = focal / Math.max(0.25, dbx * fx0 + dby * fy0 + dbz * fz0);
            ctx.moveTo(cx + (dax * rx0 + day * ry0 + daz * rz0) * iza, cy - (dax * ux0 + day * uy0 + daz * uz0) * iza);
            ctx.lineTo(cx + (dbx * rx0 + dby * ry0 + dbz * rz0) * izb, cy - (dbx * ux0 + dby * uy0 + dbz * uz0) * izb);
          }
          ctx.stroke();
          ctx.globalAlpha = 1;
        };

        drawWireList(wiresA, palette.amberWire);
        drawWireList(wiresB, palette.cyanWire);

        // Cyrus-Beck occluded CSG seams
        let nFront = 0;
        let nBack = 0;
        for (let i = 0; i < seams.length; i++) {
          const s = seams[i];
          const a = s.a, b = s.b, mid = s.mid;
          const dax = a[0] - px0, day = a[1] - py0, daz = a[2] - pz0;
          const iza = focal / Math.max(0.25, dax * fx0 + day * fy0 + daz * fz0);
          const dbx = b[0] - px0, dby = b[1] - py0, dbz = b[2] - pz0;
          const izb = focal / Math.max(0.25, dbx * fx0 + dby * fy0 + dbz * fz0);
          const pax = cx + (dax * rx0 + day * ry0 + daz * rz0) * iza;
          const pay = cy - (dax * ux0 + day * uy0 + daz * uz0) * iza;
          const pbx = cx + (dbx * rx0 + dby * ry0 + dbz * rz0) * izb;
          const pby = cy - (dbx * ux0 + dby * uy0 + dbz * uz0) * izb;

          const occ =
            rayOccludedByTetra(mid, px0 - mid[0], py0 - mid[1], pz0 - mid[2], splitCache.scaledFacesA) ||
            rayOccludedByTetra(mid, px0 - mid[0], py0 - mid[1], pz0 - mid[2], splitCache.scaledFacesB);
          if (occ) {
            const dst = seamBackBuf[nBack++];
            dst.ax = pax; dst.ay = pay; dst.bx = pbx; dst.by = pby;
          } else {
            const dst = seamFrontBuf[nFront++];
            dst.ax = pax; dst.ay = pay; dst.bx = pbx; dst.by = pby;
          }
        }

        if (nBack > 0) {
          ctx.strokeStyle = rgbStr(seamRgb, 0.34 * farScale);
          ctx.lineWidth = 0.85;
          ctx.setLineDash([3, 3]);
          ctx.beginPath();
          for (let i = 0; i < nBack; i++) {
            const s = seamBackBuf[i];
            ctx.moveTo(s.ax, s.ay);
            ctx.lineTo(s.bx, s.by);
          }
          ctx.stroke();
          ctx.setLineDash([]);
        }
        if (nFront > 0) {
          ctx.strokeStyle = rgbStr(seamRgb, (0.20 + 0.14 * stateInfo.lockStrength) * farScale);
          ctx.lineWidth = isFarSide ? 2.2 : 3.2;
          ctx.lineCap = "round";
          ctx.beginPath();
          for (let i = 0; i < nFront; i++) {
            const s = seamFrontBuf[i];
            ctx.moveTo(s.ax, s.ay);
            ctx.lineTo(s.bx, s.by);
          }
          ctx.stroke();

          ctx.strokeStyle = rgbStr(seamRgb, 0.85 * farScale);
          ctx.lineWidth = isFarSide ? 1.0 : 1.35;
          ctx.beginPath();
          for (let i = 0; i < nFront; i++) {
            const s = seamFrontBuf[i];
            ctx.moveTo(s.ax, s.ay);
            ctx.lineTo(s.bx, s.by);
          }
          ctx.stroke();
          ctx.lineCap = "butt";
        }
      }

      // ---------- 3D Machined Plate Chassis + Displaced Wave Grid ----------
      function drawPlateAndWaveMesh(cam, cx, cy, focal, slice, seamRgb, stateInfo) {
        const px0 = cam.pos[0], py0 = cam.pos[1], pz0 = cam.pos[2];
        const fx0 = cam.forward[0], fy0 = cam.forward[1], fz0 = cam.forward[2];
        const rx0 = cam.right[0], ry0 = cam.right[1], rz0 = cam.right[2];
        const ux0 = cam.up[0], uy0 = cam.up[1], uz0 = cam.up[2];
        const lkX = LIGHT_KEY[0], lkZ = LIGHT_KEY[2];

        // Project top & bottom bevel rings (72 segments)
        for (let i = 0; i <= BEZEL_SEGMENTS; i++) {
          const x = COS_BEZ[i] * BEZEL_R;
          const z = SIN_BEZ[i] * BEZEL_R;
          const dx = x - px0, dz = z - pz0;
          const dotBase = dx * fx0 + dz * fz0;
          const rightBase = dx * rx0 + dz * rz0;
          const upBase = dx * ux0 + dz * uz0;

          const izT = focal / Math.max(0.25, dotBase - py0 * fy0);
          bezTopX[i] = cx + (rightBase - py0 * ry0) * izT;
          bezTopY[i] = cy - (upBase - py0 * uy0) * izT;

          const yB = -BEZEL_H - py0;
          const izB = focal / Math.max(0.25, dotBase + yB * fy0);
          bezBotX[i] = cx + (rightBase + yB * ry0) * izB;
          bezBotY[i] = cy - (upBase + yB * uy0) * izB;
        }

        // Front-facing cylindrical bezel wall quads (directional anodized metal)
        const activeEnergy = sim.playing ? Math.min(1.25, sim.driveSmooth) : 0;
        const eNorm = Math.min(1, activeEnergy);
        const lockBoost = stateInfo.lockStrength * eNorm;
        const baseBez = palette.bezelBase;
        for (let i = 0; i < BEZEL_SEGMENTS; i++) {
          const nx = 0.5 * (COS_BEZ[i] + COS_BEZ[i + 1]);
          const nz = 0.5 * (SIN_BEZ[i] + SIN_BEZ[i + 1]);
          const wx = nx * BEZEL_R;
          const wz = nz * BEZEL_R;
          if (nx * (px0 - wx) + nz * (pz0 - wz) < -0.02) continue;
          const ndl = Math.max(0, nx * lkX + nz * lkZ);
          const shade = (0.46 + 0.16 * eNorm) + (0.58 + 0.22 * eNorm) * ndl;
          const r = Math.min(255, Math.round(baseBez[0] * shade));
          const g = Math.min(255, Math.round(baseBez[1] * shade));
          const b = Math.min(255, Math.round(baseBez[2] * shade));
          ctx.fillStyle = `rgb(${r},${g},${b})`;
          ctx.beginPath();
          ctx.moveTo(bezTopX[i], bezTopY[i]);
          ctx.lineTo(bezTopX[i + 1], bezTopY[i + 1]);
          ctx.lineTo(bezBotX[i + 1], bezBotY[i + 1]);
          ctx.lineTo(bezBotX[i], bezBotY[i]);
          ctx.closePath();
          ctx.fill();
        }

        // Bottom bevel ring
        ctx.strokeStyle = palette.bezelBot;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(bezBotX[0], bezBotY[0]);
        for (let i = 1; i <= BEZEL_SEGMENTS; i++) ctx.lineTo(bezBotX[i], bezBotY[i]);
        ctx.stroke();

        // Translucent dark-anodized plate disc at Y=0 with directional chiaroscuro gradient
        ctx.beginPath();
        ctx.moveTo(bezTopX[0], bezTopY[0]);
        for (let i = 1; i <= BEZEL_SEGMENTS; i++) ctx.lineTo(bezTopX[i], bezTopY[i]);
        ctx.closePath();
        const lkNorm = Math.hypot(lkX, lkZ) || 1;
        const lxDir = lkX / lkNorm;
        const lzDir = lkZ / lkNorm;
        const kSx = lxDir * rx0 + lzDir * rz0;
        const kSy = -(lxDir * ux0 + lzDir * uz0);
        const kLen = Math.hypot(kSx, kSy) || 1;
        const dirX = kSx / kLen;
        const dirY = kSy / kLen;
        let maxProjR = 0;
        for (let i = 0; i < BEZEL_SEGMENTS; i += 4) {
          const dProj = (bezTopX[i] - cx) * dirX + (bezTopY[i] - cy) * dirY;
          const aProj = dProj < 0 ? -dProj : dProj;
          if (aProj > maxProjR) maxProjR = aProj;
        }
        const discGrad = ctx.createLinearGradient(
          cx + dirX * maxProjR, cy + dirY * maxProjR,
          cx - dirX * maxProjR, cy - dirY * maxProjR
        );
        if (!palette.isLight) {
          const keyRim = mixRgb(palette.plateDisc, palette.bezelTopRgb, 0.18);
          const midCore = mixRgb(
            mixRgb(palette.plateDisc, [6, 8, 13], 0.22 * (1 - eNorm)),
            seamRgb,
            0.07 * eNorm + 0.09 * lockBoost
          );
          const leeBasin = mixRgb(palette.plateDisc, [3, 4, 8], 0.56);
          discGrad.addColorStop(0, rgbStr(keyRim, palette.plateAlpha));
          discGrad.addColorStop(0.48, rgbStr(midCore, Math.min(0.96, palette.plateAlpha + 0.02 * (1 - eNorm))));
          discGrad.addColorStop(1, rgbStr(leeBasin, Math.min(0.98, palette.plateAlpha + 0.05)));
        } else {
          const lightKeyRim = mixRgb(palette.plateDisc, palette.bezelTopRgb, 0.14);
          const lightLee = mixRgb(palette.plateDisc, palette.bezelBotRgb, 0.12 + 0.06 * (1 - eNorm));
          discGrad.addColorStop(0, rgbStr(lightKeyRim, palette.plateAlpha));
          discGrad.addColorStop(1, rgbStr(lightLee, palette.plateAlpha));
        }
        ctx.fillStyle = discGrad;
        ctx.fill();

        // Top bezel highlight ring
        ctx.strokeStyle = palette.bezelTop;
        ctx.lineWidth = 1.15;
        ctx.stroke();

        // 15° / 30° 3D perspective vernier rim ticks
        ctx.lineWidth = 1;
        for (let deg = 0; deg < 360; deg += 15) {
          const rad = (deg * Math.PI) / 180;
          const ca = Math.cos(rad), sa = Math.sin(rad);
          const major = deg % 30 === 0;
          const r0 = BEZEL_R + 0.006;
          const r1 = BEZEL_R + (major ? 0.044 : 0.025);

          const d0x = ca * r0 - px0, d0y = -py0, d0z = sa * r0 - pz0;
          const iz0 = focal / Math.max(0.25, d0x * fx0 + d0y * fy0 + d0z * fz0);
          const d1x = ca * r1 - px0, d1y = -py0, d1z = sa * r1 - pz0;
          const iz1 = focal / Math.max(0.25, d1x * fx0 + d1y * fy0 + d1z * fz0);

          ctx.strokeStyle = major ? palette.tick : palette.tickMinor;
          ctx.beginPath();
          ctx.moveTo(cx + (d0x * rx0 + d0y * ry0 + d0z * rz0) * iz0, cy - (d0x * ux0 + d0y * uy0 + d0z * uz0) * iz0);
          ctx.lineTo(cx + (d1x * rx0 + d1y * ry0 + d1z * rz0) * iz1, cy - (d1x * ux0 + d1y * uy0 + d1z * uz0) * iz1);
          ctx.stroke();
        }

        // NR-05 discrete 6-fold radial bezel tick-flash on STELLA LOCK / HEX ECLIPSE entry
        if (sim.nr05Flash > 0.004) {
          const nrRgb = sim.nr05Kind >= 0 ? palette.mintRgb : palette.cyanRgb;
          ctx.strokeStyle = rgbStr(nrRgb, +(0.85 * sim.nr05Flash).toFixed(3));
          ctx.lineWidth = 1.6;
          ctx.beginPath();
          for (let k = 0; k < 6; k++) {
            const rad = (k * Math.PI) / 3;
            const ca = Math.cos(rad), sa = Math.sin(rad);
            const r0 = BEZEL_R - 0.014;
            const r1 = BEZEL_R + 0.072;
            const d0x = ca * r0 - px0, d0y = -py0, d0z = sa * r0 - pz0;
            const iz0 = focal / Math.max(0.25, d0x * fx0 + d0y * fy0 + d0z * fz0);
            const d1x = ca * r1 - px0, d1y = -py0, d1z = sa * r1 - pz0;
            const iz1 = focal / Math.max(0.25, d1x * fx0 + d1y * fy0 + d1z * fz0);
            ctx.moveTo(cx + (d0x * rx0 + d0y * ry0 + d0z * rz0) * iz0, cy - (d0x * ux0 + d0y * uy0 + d0z * uz0) * iz0);
            ctx.lineTo(cx + (d1x * rx0 + d1y * ry0 + d1z * rz0) * iz1, cy - (d1x * ux0 + d1y * uy0 + d1z * uz0) * iz1);
          }
          ctx.stroke();
        }

        // 26x26 circular-clipped 3D displaced standing-wave wireframe grid
        updateWaveGridCache();
        const carrierAmp = sim.playing ? Math.min(1, sim.driveSmooth) : 0;
        const waveScale = 0.015 + 0.026 * carrierAmp * Math.sin(sim.wavePhase * 0.65);

        for (let i = 0; i < WAVE_NODE_COUNT; i++) {
          const x = waveNodeX[i];
          const z = waveNodeZ[i];
          const y = waveNodeU[i] * waveScale;
          const dx = x - px0, dy = y - py0, dz = z - pz0;
          const iz = focal / Math.max(0.25, dx * fx0 + dy * fy0 + dz * fz0);
          waveNodeSX[i] = cx + (dx * rx0 + dy * ry0 + dz * rz0) * iz;
          waveNodeSY[i] = cy - (dx * ux0 + dy * uy0 + dz * uz0) * iz;
        }

        // Batch segments into 3 strain buckets for minimal draw calls
        ctx.lineWidth = 0.75;
        const alphaScale = 0.40 + 0.60 * eNorm;
        const bucketStyles = [
          palette.isLight
            ? `rgba(28,25,23,${(0.08 * alphaScale).toFixed(3)})`
            : `rgba(236,232,223,${(0.07 * alphaScale).toFixed(3)})`,
          rgbStr(palette.cyanRgb, (palette.isLight ? 0.22 : 0.19) * alphaScale),
          rgbStr(palette.amberRgb, (palette.isLight ? 0.30 : 0.26) * alphaScale)
        ];
        for (let b = 0; b < 3; b++) {
          ctx.strokeStyle = bucketStyles[b];
          ctx.beginPath();
          for (let s = 0; s < WAVE_SEGS.length; s += 2) {
            const i0 = WAVE_SEGS[s];
            const i1 = WAVE_SEGS[s + 1];
            const absU = 0.5 * (Math.abs(waveNodeU[i0]) + Math.abs(waveNodeU[i1]));
            const bin = absU < 0.12 ? 0 : absU < 0.34 ? 1 : 2;
            if (bin !== b) continue;
            ctx.moveTo(waveNodeSX[i0], waveNodeSY[i0]);
            ctx.lineTo(waveNodeSX[i1], waveNodeSY[i1]);
          }
          ctx.stroke();
        }

        // Optional Y=0 equatorial chord overlay (exact MERK_TO_PLATE coaxial match)
        if (sim.chordOverlay) {
          const chordR = 2 * D_CHORD;
          const strokeTri3D = (pts, color, lw, dash) => {
            ctx.strokeStyle = color;
            ctx.lineWidth = lw;
            ctx.setLineDash(dash);
            ctx.beginPath();
            for (let i = 0; i < pts.length; i++) {
              const wx = pts[i][0] * chordR;
              const wz = pts[i][1] * chordR;
              const dx = wx - px0, dy = -py0, dz = wz - pz0;
              const iz = focal / Math.max(0.25, dx * fx0 + dy * fy0 + dz * fz0);
              const sx = cx + (dx * rx0 + dy * ry0 + dz * rz0) * iz;
              const sy = cy - (dx * ux0 + dy * uy0 + dz * uz0) * iz;
              if (i === 0) ctx.moveTo(sx, sy);
              else ctx.lineTo(sx, sy);
            }
            ctx.closePath();
            ctx.stroke();
            ctx.setLineDash([]);
          };

          if (slice.inter.length >= 3) {
            ctx.fillStyle = rgbStr(seamRgb, 0.08 + 0.06 * stateInfo.lockStrength);
            ctx.beginPath();
            for (let i = 0; i < slice.inter.length; i++) {
              const wx = slice.inter[i][0] * chordR;
              const wz = slice.inter[i][1] * chordR;
              const dx = wx - px0, dy = -py0, dz = wz - pz0;
              const iz = focal / Math.max(0.25, dx * fx0 + dy * fy0 + dz * fz0);
              const sx = cx + (dx * rx0 + dy * ry0 + dz * rz0) * iz;
              const sy = cy - (dx * ux0 + dy * uy0 + dz * uz0) * iz;
              if (i === 0) ctx.moveTo(sx, sy);
              else ctx.lineTo(sx, sy);
            }
            ctx.closePath();
            ctx.fill();
            strokeTri3D(slice.inter, rgbStr(seamRgb, 0.78), 1.3, []);
          }

          strokeTri3D(slice.triA, rgbStr(palette.amberRgb, 0.62), 1.0, [4, 3]);
          strokeTri3D(slice.triB, rgbStr(palette.cyanRgb, 0.62), 1.0, [4, 3]);
        } else {
          // Subtle coaxial datum cross when CHORD is hidden
          const dr = 0.045;
          ctx.strokeStyle = palette.tick;
          ctx.lineWidth = 1;
          ctx.beginPath();
          for (let k = 0; k < 2; k++) {
            const x0 = k === 0 ? -dr : 0, z0 = k === 0 ? 0 : -dr;
            const x1 = k === 0 ? dr : 0, z1 = k === 0 ? 0 : dr;
            const d0x = x0 - px0, d0y = -py0, d0z = z0 - pz0;
            const iz0 = focal / Math.max(0.25, d0x * fx0 + d0y * fy0 + d0z * fz0);
            const d1x = x1 - px0, d1y = -py0, d1z = z1 - pz0;
            const iz1 = focal / Math.max(0.25, d1x * fx0 + d1y * fy0 + d1z * fz0);
            ctx.moveTo(cx + (d0x * rx0 + d0y * ry0 + d0z * rz0) * iz0, cy - (d0x * ux0 + d0y * uy0 + d0z * uz0) * iz0);
            ctx.lineTo(cx + (d1x * rx0 + d1y * ry0 + d1z * rz0) * iz1, cy - (d1x * ux0 + d1y * uy0 + d1z * uz0) * iz1);
          }
          ctx.stroke();
        }

        // 6 counter-rotating 3D rim transducer clamps at (triA/B * (PLATE_R + 0.025))
        const clampR = PLATE_R + 0.025;
        for (let k = 0; k < 3; k++) {
          const ax = slice.triA[k][0] * clampR;
          const az = slice.triA[k][1] * clampR;
          const dax = ax - px0, day = -py0, daz = az - pz0;
          const iza = focal / Math.max(0.25, dax * fx0 + day * fy0 + daz * fz0);
          const asx = cx + (dax * rx0 + day * ry0 + daz * rz0) * iza;
          const asy = cy - (dax * ux0 + day * uy0 + daz * uz0) * iza;
          ctx.fillStyle = rgbStr(palette.amberRgb, 0.96);
          ctx.fillRect(asx - 3.5, asy - 4.5, 7, 7);

          const bx = slice.triB[k][0] * clampR;
          const bz = slice.triB[k][1] * clampR;
          const dbx = bx - px0, dby = -py0, dbz = bz - pz0;
          const izb = focal / Math.max(0.25, dbx * fx0 + dby * fy0 + dbz * fz0);
          const bsx = cx + (dbx * rx0 + dby * ry0 + dbz * rz0) * izb;
          const bsy = cy - (dbx * ux0 + dby * uy0 + dbz * uz0) * izb;
          ctx.fillStyle = rgbStr(palette.cyanRgb, 0.96);
          ctx.beginPath();
          ctx.arc(bsx, bsy - 1, 3.8, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      // ---------- Z-Buffered 16,384 3D Silica Sand Dunes & Saltation ----------
      function rasterizeSand3D(cam, stageW, stageH, lay, stateInfo) {
        if (!sandImg || !sandU32 || !sandZBuf) return;
        if (!grains.cacheValid) refreshGrainFieldCache(grains, fieldGrid);

        sandU32.fill(0);
        sandZBuf.fill(0xffff);

        const maxH = buildDuneHeightfield(grains);
        const maxRidgeY = Math.min(0.062, maxH * 0.0056);
        let maxHopY = 0;

        const sw = sandW;
        const sh = sandH;
        const scaleX = sw / stageW;
        const scaleY = sh / stageH;
        const cx = lay.stageCx * scaleX;
        const cy = lay.stageCy * scaleY;
        const focalX = lay.focal * scaleX;
        const focalY = lay.focal * scaleY;

        const px0 = cam.pos[0], py0 = cam.pos[1], pz0 = cam.pos[2];
        const fx0 = cam.forward[0], fy0 = cam.forward[1], fz0 = cam.forward[2];
        const rx0 = cam.right[0], ry0 = cam.right[1], rz0 = cam.right[2];
        const ux0 = cam.up[0], uy0 = cam.up[1], uz0 = cam.up[2];

        const activeLut = stateInfo.state === "STELLA LOCK"
          ? sandLuts3D.lock
          : stateInfo.state === "HEX ECLIPSE"
            ? sandLuts3D.eclipse
            : sandLuts3D.flux;

        const carrierAmp = sim.playing ? Math.min(1, sim.driveSmooth) : 0;
        const waveScale = 0.015 + 0.026 * carrierAmp * Math.sin(sim.wavePhase * 0.65);
        const saltActive = sim.playing && sim.driveSmooth > 0;
        const ds = sim.driveSmooth;
        const hopPhase = sim.wavePhase * 1.85;
        const cosH = Math.cos(hopPhase);
        const sinH = Math.sin(hopPhase);
        const fgThresh = sim.camDist * 0.98;
        const shCol = sandShadowU32;
        const zBuf = sandZBuf;
        const u32 = sandU32;
        const h128 = height128;
        const d128 = density128;
        const s128 = shade128;

        const gx = grains.x;
        const gz = grains.z;
        const gLU = grains.lastU;
        const gLD = grains.lastDiff;
        const gCos = grains.cosA;
        const gSin = grains.sinA;
        const n = grains.count;

        for (let i = 0; i < n; i++) {
          const x = gx[i];
          const z = gz[i];

          let cix = ((x + 1) * 63.5) | 0;
          let ciz = ((z + 1) * 63.5) | 0;
          if (cix < 1) cix = 1; else if (cix > 126) cix = 126;
          if (ciz < 1) ciz = 1; else if (ciz > 126) ciz = 126;
          const cIdx = (ciz << 7) | cix;

          const yWave = gLU[i] * waveScale;
          const rh = h128[cIdx] * 0.0056;
          const yRidge = rh < 0.062 ? rh : 0.062;

          let yHop = 0;
          if (saltActive) {
            const diff = gLD[i];
            const absDiff = diff < 0 ? -diff : diff;
            if (absDiff > 0.018) {
              const sWave = 0.5 + 0.5 * (sinH * gCos[i] + cosH * gSin[i]);
              yHop = 0.34 * diff * diff * ds * sWave;
              if (yHop > 0.088) yHop = 0.088;
              if (yHop > maxHopY) maxHopY = yHop;
            }
          }

          const y = yWave + yRidge + yHop;
          const dx = x - px0;
          const dy = y - py0;
          const dz = z - pz0;
          const vz = dx * fx0 + dy * fy0 + dz * fz0;
          if (vz <= 0.25) continue;

          const invZ = 1 / vz;
          const sx = (cx + (dx * rx0 + dy * ry0 + dz * rz0) * focalX * invZ) | 0;
          const sy = (cy - (dx * ux0 + dy * uy0 + dz * uz0) * focalY * invZ) | 0;
          if (sx < 0 || sx >= sw - 1 || sy < 0 || sy >= sh - 1) continue;

          let z16 = (vz * 4096) | 0;
          if (z16 < 1) z16 = 1; else if (z16 > 65534) z16 = 65534;

          let dBin = d128[cIdx];
          if (dBin > 15) dBin = 15;
          else if (dBin < 1) dBin = 1;

          let shadeIdx = s128[cIdx];
          if (yHop > 0.015) {
            shadeIdx = 6;
            dBin = dBin + 4;
            if (dBin > 15) dBin = 15;
          }
          const col = activeLut[(shadeIdx << 4) | dBin];

          const pIdx = sy * sw + sx;
          if (z16 <= zBuf[pIdx]) {
            zBuf[pIdx] = z16;
            u32[pIdx] = col;
          }

          if (vz < fgThresh) {
            if (z16 <= zBuf[pIdx + 1]) { zBuf[pIdx + 1] = z16; u32[pIdx + 1] = col; }
            const pRow = pIdx + sw;
            if (z16 <= zBuf[pRow]) { zBuf[pRow] = z16; u32[pRow] = col; }
            if (z16 <= zBuf[pRow + 1]) { zBuf[pRow + 1] = z16; u32[pRow + 1] = col; }
          }

          if (yRidge > 0.012 && sy + 1 < sh) {
            const sIdx = pIdx + sw;
            const zs = z16 + 14;
            if (zs < zBuf[sIdx]) {
              zBuf[sIdx] = zs;
              u32[sIdx] = shCol;
            }
          }
        }

        sim.maxRidgeY = maxRidgeY;
        sim.maxHopY = maxHopY;
        sand3dCtx.putImageData(sandImg, 0, 0);
      }

      // ---------- Main Frame Draw ----------
      function draw() {
        if (splitCache.theta !== sim.theta) {
          buildSplitCache(sim.theta, splitCache);
        }
        latestCsg = splitCache.csg;
        latestState = getTwistState(sim.theta);
        const slice = splitCache.slice;

        ctx.drawImage(bgCanvas, 0, 0, width, height);

        const lay = computeLayout();
        const cam = buildCamera(sim.yaw, sim.pitch, sim.camDist);
        const stateInfo = latestState;
        const seamRgb = mixRgb(palette.uvRgb, palette.mintRgb, stateInfo.lockStrength);
        const stateColor = stateInfo.state === "STELLA LOCK"
          ? palette.lockHex
          : stateInfo.state === "HEX ECLIPSE"
            ? palette.eclipseHex
            : palette.fluxHex;

        // Z-buffered 3D sand dunes offscreen render
        rasterizeSand3D(cam, lay.stageW, height, lay, stateInfo);

        // Clip 3D stage region cleanly so orbit/zoom never bleeds into telemetry spine
        ctx.save();
        ctx.beginPath();
        ctx.rect(0, 0, lay.stageW, height);
        ctx.clip();

        const viewAbove = cam.pos[1] >= 0;
        if (viewAbove) {
          if (sim.chordOverlay) {
            drawMerkabaHalf(
              splitCache.subFrags, splitCache.subWiresA, splitCache.subWiresB,
              splitCache.subSeams, true, cam, lay.stageCx, lay.stageCy, lay.focal, stateInfo, seamRgb
            );
          }
          drawPlateAndWaveMesh(cam, lay.stageCx, lay.stageCy, lay.focal, slice, seamRgb, stateInfo);
          ctx.drawImage(sand3dCanvas, 0, 0, lay.stageW, height);
          if (sim.chordOverlay) {
            drawMerkabaHalf(
              splitCache.supraFrags, splitCache.supraWiresA, splitCache.supraWiresB,
              splitCache.supraSeams, false, cam, lay.stageCx, lay.stageCy, lay.focal, stateInfo, seamRgb
            );
          }
        } else {
          if (sim.chordOverlay) {
            drawMerkabaHalf(
              splitCache.supraFrags, splitCache.supraWiresA, splitCache.supraWiresB,
              splitCache.supraSeams, true, cam, lay.stageCx, lay.stageCy, lay.focal, stateInfo, seamRgb
            );
          }
          ctx.drawImage(sand3dCanvas, 0, 0, lay.stageW, height);
          drawPlateAndWaveMesh(cam, lay.stageCx, lay.stageCy, lay.focal, slice, seamRgb, stateInfo);
          if (sim.chordOverlay) {
            drawMerkabaHalf(
              splitCache.subFrags, splitCache.subWiresA, splitCache.subWiresB,
              splitCache.subSeams, false, cam, lay.stageCx, lay.stageCy, lay.focal, stateInfo, seamRgb
            );
          }
        }

        // Subtle stage top-left readout
        ctx.font = MONO_FONT;
        ctx.textAlign = "left";
        ctx.textBaseline = "top";
        ctx.fillStyle = palette.textMuted;
        const elevDeg = Math.round((sim.pitch * 180) / Math.PI);
        ctx.fillText(`ELEV ${elevDeg}° · 交線 ${latestCsg.seams.length}`, 14, 14);
        ctx.restore();

        // Telemetry spine
        ctx.font = MONO_FONT;
        const twistStr = stateInfo.relDeg.toFixed(1).padStart(5, " ");
        const coreStr = latestCsg.coreVolPct.toFixed(1);
        const lockStr = sim.lockDisplay.toFixed(1).padStart(4, " ");
        const signRate = sim.lockRate >= 0 ? "+" : "";
        const rateStr = `${signRate}${sim.lockRate.toFixed(1)}/s`;
        const hLabel = HARMONICS[sim.harmonicIdx].label;
        const stateLabel = STATE_LABELS_JA[stateInfo.state] || stateInfo.state;

        if (lay.isWide) {
          const rx = Math.round(lay.rightX + lay.rightW * 0.5);
          const scopeR = Math.min(lay.rightW * 0.36, 48);
          const scopeCy = 80;
          drawGM05Lissajous(rx, scopeCy, scopeR, (2 * sim.theta) % (Math.PI * 2), stateColor);

          ctx.textAlign = "center";
          ctx.textBaseline = "top";
          ctx.fillStyle = palette.textMuted;
          ctx.fillText(`同期 · ${hLabel}`, rx, scopeCy + scopeR + 10);

          const regY = scopeCy + scopeR + 40;
          ctx.fillStyle = palette.textPrimary;
          ctx.fillText(`LOCK ${lockStr}%`, rx, regY);
          ctx.fillStyle = sim.lockRate >= 0 ? palette.lockHex : palette.fluxHex;
          ctx.fillText(rateStr, rx, regY + 18);

          ctx.strokeStyle = palette.hairlineSoft;
          ctx.beginPath();
          ctx.moveTo(lay.rightX + 16, regY + 44);
          ctx.lineTo(width - 16, regY + 44);
          ctx.stroke();

          if (sim.nr05Flash > 0.004) {
            const nrRgb = sim.nr05Kind >= 0 ? palette.mintRgb : palette.cyanRgb;
            const bx = lay.rightX + 16;
            const by = regY + 52;
            const bw = lay.rightW - 32;
            const bh = 18;
            ctx.fillStyle = rgbStr(nrRgb, +(0.16 * sim.nr05Flash).toFixed(3));
            ctx.fillRect(bx, by, bw, bh);
            ctx.strokeStyle = rgbStr(nrRgb, +(0.85 * sim.nr05Flash).toFixed(3));
            ctx.lineWidth = 1;
            ctx.strokeRect(bx + 0.5, by + 0.5, bw - 1, bh - 1);
            ctx.beginPath();
            ctx.moveTo(bx, by + 3); ctx.lineTo(bx, by); ctx.lineTo(bx + 3, by);
            ctx.moveTo(bx + bw - 3, by); ctx.lineTo(bx + bw, by); ctx.lineTo(bx + bw, by + 3);
            ctx.moveTo(bx, by + bh - 3); ctx.lineTo(bx, by + bh); ctx.lineTo(bx + 3, by + bh);
            ctx.moveTo(bx + bw - 3, by + bh); ctx.lineTo(bx + bw, by + bh); ctx.lineTo(bx + bw, by + bh - 3);
            ctx.stroke();
          }

          ctx.fillStyle = stateColor;
          ctx.fillText(stateLabel, rx, regY + 56);
          ctx.fillStyle = palette.textPrimary;
          ctx.fillText(`Δθ ${twistStr}°`, rx, regY + 76);
          ctx.fillStyle = palette.textMuted;
          ctx.fillText(`CORE ${coreStr}%`, rx, regY + 96);

          const carrierEnergy = sim.playing ? Math.min(1, sim.driveSmooth) : 0;
          drawLB04Carrier(lay.rightX + 18, width - 18, height - 28, 10, sim.wavePhase, carrierEnergy);
        } else {
          ctx.textAlign = "right";
          ctx.textBaseline = "bottom";
          const rightEdge = width - 12;
          const bottomEdge = height - 10;
          const narrowStateTxt = `${stateLabel} · ${hLabel}`;
          if (sim.nr05Flash > 0.004) {
            const nrRgb = sim.nr05Kind >= 0 ? palette.mintRgb : palette.cyanRgb;
            const tw = ctx.measureText(narrowStateTxt).width;
            const bx = rightEdge - tw - 6;
            const by = bottomEdge - 15;
            const bw = tw + 12;
            const bh = 17;
            ctx.fillStyle = rgbStr(nrRgb, +(0.16 * sim.nr05Flash).toFixed(3));
            ctx.fillRect(bx, by, bw, bh);
            ctx.strokeStyle = rgbStr(nrRgb, +(0.85 * sim.nr05Flash).toFixed(3));
            ctx.lineWidth = 1;
            ctx.strokeRect(bx + 0.5, by + 0.5, bw - 1, bh - 1);
            ctx.beginPath();
            ctx.moveTo(bx, by + 3); ctx.lineTo(bx, by); ctx.lineTo(bx + 3, by);
            ctx.moveTo(bx + bw - 3, by); ctx.lineTo(bx + bw, by); ctx.lineTo(bx + bw, by + 3);
            ctx.moveTo(bx, by + bh - 3); ctx.lineTo(bx, by + bh); ctx.lineTo(bx + 3, by + bh);
            ctx.moveTo(bx + bw - 3, by + bh); ctx.lineTo(bx + bw, by + bh); ctx.lineTo(bx + bw, by + bh - 3);
            ctx.stroke();
          }
          ctx.fillStyle = stateColor;
          ctx.fillText(narrowStateTxt, rightEdge, bottomEdge);
          ctx.fillStyle = palette.textPrimary;
          ctx.fillText(`LOCK ${lockStr}% · Δθ ${twistStr}°`, rightEdge, bottomEdge - 17);
        }
      }

      // ---------- Optional Muted-by-Default WebAudio Harmonic Tone ----------
      function createSeamlessAirBuffer(ctx) {
        const sr = ctx.sampleRate || 44100;
        const len = Math.floor(sr * 4);
        const buf = ctx.createBuffer(1, len, sr);
        const data = buf.getChannelData(0);
        const rng = mulberry32(GRAIN_SEED ^ 0x9e3779b9);
        for (let i = 0; i < len; i++) {
          data[i] = rng() * 2 - 1;
        }
        // Warm up 1-pole leaky lowpass over tail so index len-1 wraps seamlessly into index 0
        const alpha = 0.085;
        let lp = 0;
        const warmStart = Math.max(0, len - 4096);
        for (let i = warmStart; i < len; i++) {
          lp += alpha * (data[i] - lp);
        }
        let sum = 0;
        for (let i = 0; i < len; i++) {
          lp += alpha * (data[i] - lp);
          data[i] = lp;
          sum += lp;
        }
        const mean = sum / len;
        let sq = 0;
        for (let i = 0; i < len; i++) {
          const v = data[i] - mean;
          data[i] = v;
          sq += v * v;
        }
        const rms = Math.sqrt(sq / len) || 1;
        const norm = 0.35 / rms;
        for (let i = 0; i < len; i++) {
          data[i] *= norm;
        }
        return buf;
      }

      function ensureToneEngine() {
        const AC = typeof window !== "undefined" && (window.AudioContext || window.webkitAudioContext);
        if (!AC) {
          sim.toneEnabled = false;
          return false;
        }
        if (!audioCtx) {
          audioCtx = new AC();
          const hidden = typeof document !== "undefined" && Boolean(document.hidden);
          const p = computeToneParams(sim, latestState, latestCsg, hidden);

          toneMasterGain = audioCtx.createGain();
          toneMasterGain.gain.value = 0;
          toneMasterGain.connect(audioCtx.destination);

          toneOscFund = audioCtx.createOscillator();
          toneOscFund.type = "sine";
          toneOscFund.frequency.value = p.fundHz;
          toneFundGain = audioCtx.createGain();
          toneFundGain.gain.value = 0.86;
          toneOscFund.connect(toneFundGain);
          toneFundGain.connect(toneMasterGain);

          toneOscSub = audioCtx.createOscillator();
          toneOscSub.type = "sine";
          toneOscSub.frequency.value = p.subHz;
          toneSubGain = audioCtx.createGain();
          toneSubGain.gain.value = 0.36;
          toneOscSub.connect(toneSubGain);
          toneSubGain.connect(toneMasterGain);

          toneOscHarm = audioCtx.createOscillator();
          toneOscHarm.type = "triangle";
          toneOscHarm.frequency.value = p.harmHz;
          toneFilter = audioCtx.createBiquadFilter();
          toneFilter.type = "lowpass";
          toneFilter.frequency.value = p.filterHz;
          toneFilter.Q.value = 0.85;
          toneHarmGain = audioCtx.createGain();
          toneHarmGain.gain.value = p.harmLevel;
          toneOscHarm.connect(toneFilter);
          toneFilter.connect(toneHarmGain);
          toneHarmGain.connect(toneMasterGain);

          toneNoiseSrc = audioCtx.createBufferSource();
          toneNoiseSrc.buffer = createSeamlessAirBuffer(audioCtx);
          toneNoiseSrc.loop = true;
          toneAirFilter = audioCtx.createBiquadFilter();
          toneAirFilter.type = "bandpass";
          toneAirFilter.frequency.value = p.airHz;
          toneAirFilter.Q.value = 2.0;
          toneAirGain = audioCtx.createGain();
          toneAirGain.gain.value = p.airLevel;
          toneNoiseSrc.connect(toneAirFilter);
          toneAirFilter.connect(toneAirGain);
          toneAirGain.connect(toneMasterGain);

          toneOscFund.start();
          toneOscSub.start();
          toneOscHarm.start();
          toneNoiseSrc.start();
          toneResting = true;
          toneSilentSince = -1;
        }
        if (audioCtx.state === "suspended" && typeof audioCtx.resume === "function") {
          audioCtx.resume().catch(() => {
            sim.toneEnabled = false;
            syncButtons();
            updateToneEngine();
          });
        }
        return true;
      }

      function updateToneEngine() {
        if (!audioCtx || !toneMasterGain) return;
        const hidden = typeof document !== "undefined" && Boolean(document.hidden);
        const p = computeToneParams(sim, latestState, latestCsg, hidden);
        const now = audioCtx.currentTime;

        if (p.targetGain > 0) {
          if (toneResting) {
            toneOscFund.frequency.setValueAtTime(p.fundHz, now);
            toneOscSub.frequency.setValueAtTime(p.subHz, now);
            toneOscHarm.frequency.setValueAtTime(p.harmHz, now);
            toneFilter.frequency.setValueAtTime(p.filterHz, now);
            toneHarmGain.gain.setValueAtTime(p.harmLevel, now);
            toneAirFilter.frequency.setValueAtTime(p.airHz, now);
            toneAirGain.gain.setValueAtTime(p.airLevel, now);
            toneResting = false;
            toneSilentSince = -1;
          } else {
            toneOscFund.frequency.setTargetAtTime(p.fundHz, now, 0.045);
            toneOscSub.frequency.setTargetAtTime(p.subHz, now, 0.045);
            toneOscHarm.frequency.setTargetAtTime(p.harmHz, now, 0.045);
            toneFilter.frequency.setTargetAtTime(p.filterHz, now, 0.06);
            toneHarmGain.gain.setTargetAtTime(p.harmLevel, now, 0.06);
            toneAirFilter.frequency.setTargetAtTime(p.airHz, now, 0.06);
            toneAirGain.gain.setTargetAtTime(p.airLevel, now, 0.06);
          }
          toneMasterGain.gain.setTargetAtTime(p.targetGain, now, 0.045);
        } else if (!toneResting) {
          if (toneSilentSince < 0) {
            toneSilentSince = now;
            toneMasterGain.gain.setTargetAtTime(0.0, now, 0.035);
          } else if (now - toneSilentSince > 0.35) {
            toneMasterGain.gain.setValueAtTime(0.0, now);
            toneResting = true;
          }
        }
      }

      // ---------- Animation Loop ----------
      let lastDrawTime = 0;

      function requestTick() {
        if (!loopActive && !document.hidden) {
          loopActive = true;
          lastTime = 0;
          lastDrawTime = 0;
          rafId = requestAnimationFrame(tick);
        }
      }

      function tick(now) {
        if (document.hidden) {
          loopActive = false;
          updateToneEngine();
          return;
        }
        let hasHostFocus = typeof document.hasFocus !== "function" || document.hasFocus();
        if (!hasHostFocus && typeof window !== "undefined" && window.parent && window.parent !== window) {
          try {
            hasHostFocus = typeof window.parent.document.hasFocus === "function" && window.parent.document.hasFocus();
          } catch (_) {}
        }
        if (!hasHostFocus && lastDrawTime && (now - lastDrawTime) < 38) {
          rafId = requestAnimationFrame(tick);
          return;
        }
        if (!lastTime) lastTime = now;
        const rawDt = Math.min(Math.max(0, (now - lastTime) / 1000), 0.065);
        lastTime = now;
        lastDrawTime = now;

        const scaledDt = stepSimulation(sim, rawDt);
        if (scaledDt > 0) {
          if (splitCache.theta !== sim.theta) buildSplitCache(sim.theta, splitCache);
          latestCsg = splitCache.csg;
          latestState = getTwistState(sim.theta);
          stepNR05StateFlash(sim, latestState.state, rawDt, reducedMotion);
          buildFieldGrid(sim.theta, latestCsg.coreVolPct, sim.harmonicIdx, fieldGrid);
          sim.nodalLockPct = stepGrains(grains, fieldGrid, scaledDt, sim.wavePhase);

          const dv = (sim.nodalLockPct - sim.prevLockRaw) / Math.max(rawDt, 0.016);
          sim.prevLockRaw = sim.nodalLockPct;
          sim.lockDisplay += (sim.nodalLockPct - sim.lockDisplay) * (1 - Math.exp(-10 * rawDt));
          sim.lockRate += (dv - sim.lockRate) * (1 - Math.exp(-4 * rawDt));
        } else {
          sim.nr05Flash = 0;
          sim.lockRate *= Math.exp(-8 * rawDt);
          if (Math.abs(sim.lockRate) < 0.05) sim.lockRate = 0;
        }

        const camMoving =
          dragging ||
          Math.abs(sim.yaw - sim.yawTarget) > 1e-4 ||
          Math.abs(sim.pitch - sim.pitchTarget) > 1e-4 ||
          Math.abs(sim.camDist - sim.camDistTarget) > 1e-4;

        updateToneEngine();
        draw();

        const needsLoop =
          (sim.playing && (sim.driveSmooth > 0 || sim.driveTarget > 0)) ||
          camMoving ||
          sim.nr05Flash > 0.001 ||
          Math.abs(sim.lockRate) > 0.05;
        if (needsLoop) {
          rafId = requestAnimationFrame(tick);
        } else {
          loopActive = false;
        }
      }

      // ---------- Controls ----------
      function syncButtons() {
        btnPlay.textContent = sim.playing ? "停止" : "再生";
        btnPlay.setAttribute("aria-label", sim.playing ? "Pause resonator (停止)" : "Play resonator (再生)");
        btnPlay.setAttribute("aria-pressed", String(sim.playing));
        btnHarmonic.textContent = `MODE: ${HARMONICS[sim.harmonicIdx].label}`;
        btnView.textContent = `VIEW: ${VIEW_PRESETS[sim.viewIdx].label}`;
        btnOverlay.setAttribute("aria-pressed", String(sim.chordOverlay));
        btnOverlay.style.borderColor = sim.chordOverlay ? "var(--primary)" : "var(--border)";
        btnDetent.setAttribute("aria-pressed", String(sim.detent));
        btnDetent.style.borderColor = sim.detent ? "var(--primary)" : "var(--border)";
        btnTone.textContent = "TONE";
        btnTone.setAttribute("aria-pressed", String(sim.toneEnabled));
        btnTone.style.borderColor = sim.toneEnabled ? "var(--primary)" : "var(--border)";
        btnTone.style.color = sim.toneEnabled ? "var(--foreground)" : "var(--muted-foreground)";
      }

      btnPlay.addEventListener("click", () => {
        sim.playing = !sim.playing;
        syncButtons();
        updateToneEngine();
        draw();
        requestTick();
      });

      btnHarmonic.addEventListener("click", () => {
        sim.harmonicIdx = (sim.harmonicIdx + 1) % HARMONICS.length;
        syncButtons();
        updateToneEngine();
        if (!sim.playing || sim.driveSmooth === 0) {
          settleGrainsDeterministic(38, 0.028);
        } else {
          buildFieldGrid(sim.theta, latestCsg.coreVolPct, sim.harmonicIdx, fieldGrid);
          refreshGrainFieldCache(grains, fieldGrid);
        }
        draw();
        requestTick();
      });

      btnView.addEventListener("click", () => {
        sim.viewIdx = (sim.viewIdx + 1) % VIEW_PRESETS.length;
        const p = VIEW_PRESETS[sim.viewIdx];
        sim.pitchTarget = p.pitch;
        sim.camDistTarget = p.camDist;
        syncButtons();
        draw();
        requestTick();
      });

      btnOverlay.addEventListener("click", () => {
        sim.chordOverlay = !sim.chordOverlay;
        syncButtons();
        draw();
        requestTick();
      });

      btnDetent.addEventListener("click", () => {
        sim.detent = !sim.detent;
        syncButtons();
        draw();
        requestTick();
      });

      btnScatter.addEventListener("click", () => {
        scatterGrains(grains, mulberry32(scatterSeed++));
        refreshGrainFieldCache(grains, fieldGrid);
        const m = measureNodalLock(grains, fieldGrid);
        sim.nodalLockPct = m.nodalLockPct;
        sim.lockDisplay = m.nodalLockPct;
        sim.prevLockRaw = m.nodalLockPct;
        sim.lockRate = 0;
        draw();
        requestTick();
      });

      btnTone.addEventListener("click", () => {
        if (!sim.toneEnabled) {
          sim.toneEnabled = true;
          if (!ensureToneEngine()) {
            sim.toneEnabled = false;
          }
        } else {
          sim.toneEnabled = false;
        }
        syncButtons();
        updateToneEngine();
      });

      driveSlider.addEventListener("input", () => {
        const val = Number(driveSlider.value) / 100;
        sim.driveTarget = val;
        if (val === 0) sim.driveSmooth = 0;
        driveReadout.textContent = `${val.toFixed(2)}×`;
        updateToneEngine();
        requestTick();
      });

      canvas.addEventListener("pointerdown", (e) => {
        dragging = true;
        dragX = e.clientX;
        dragY = e.clientY;
        if (canvas.setPointerCapture) canvas.setPointerCapture(e.pointerId);
        requestTick();
      });

      canvas.addEventListener("pointermove", (e) => {
        if (!dragging) return;
        const dx = e.clientX - dragX;
        const dy = e.clientY - dragY;
        dragX = e.clientX;
        dragY = e.clientY;
        sim.yawTarget += dx * 0.008;
        sim.pitchTarget = Math.max(-1.22, Math.min(1.48, sim.pitchTarget + dy * 0.007));
        requestTick();
      });

      const endDrag = () => { dragging = false; };
      canvas.addEventListener("pointerup", endDrag);
      canvas.addEventListener("pointercancel", endDrag);

      canvas.addEventListener("wheel", (e) => {
        if (!e.shiftKey && !e.ctrlKey && !e.metaKey) return;
        e.preventDefault();
        sim.camDistTarget = Math.max(2.15, Math.min(4.15, sim.camDistTarget + e.deltaY * 0.002));
        requestTick();
      }, { passive: false });

      canvas.addEventListener("dblclick", () => {
        const p = VIEW_PRESETS[sim.viewIdx];
        sim.yawTarget = 0.42;
        sim.pitchTarget = p.pitch;
        sim.camDistTarget = p.camDist;
        requestTick();
      });

      function onThemeChange() {
        palette = resolveThemePalette();
        bakeSandLuts();
        bakeBackground();
        draw();
        requestTick();
      }
      window.addEventListener("themechange", onThemeChange);
      if (typeof MutationObserver !== "undefined") {
        new MutationObserver(onThemeChange).observe(document.documentElement, {
          attributes: true,
          attributeFilter: ["class", "style", "data-theme"]
        });
      }
      window.addEventListener("resize", resize);
      if (typeof ResizeObserver === "function") {
        const ro = new ResizeObserver(() => resize());
        ro.observe(canvas.parentElement || canvas);
      }
      window.addEventListener("pagehide", () => {
        if (audioCtx && toneMasterGain) {
          toneMasterGain.gain.setTargetAtTime(0.0, audioCtx.currentTime, 0.01);
          toneResting = true;
          toneSilentSince = -1;
        }
      });
      if (typeof document !== "undefined" && document.addEventListener) {
        document.addEventListener("visibilitychange", () => {
          updateToneEngine();
          if (!document.hidden) requestTick();
        });
      }

      // ---------- Deterministic primeFrame Mount ----------
      bakeSandLuts();
      settleGrainsDeterministic(42, 0.028);
      syncButtons();
      resize();
      requestTick();
      void rafId;
    })();
  