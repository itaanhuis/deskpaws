/**
 * Original, fully procedural SVG characters (no bitmap sprites): a dog or a cat,
 * styled as "Adam" (blue bandana / collar, eyebrows) or "Eva" (bow, lashes, blush).
 *
 * Everything is driven by a PetFrame: pose (stand/walk/sit/sleep/jump/fall/drag),
 * mode (idle/listening/thinking/speaking/task), walk phase, gaze, blink and the
 * lip-sync mouth value. The art faces right; facing left mirrors the body while
 * state props (Zzz, thought bubble…) are drawn un-mirrored so text stays readable.
 */
import type { JSX } from 'react';
import { PALETTES, type Animal, type Palette, type Persona } from './palettes';

export type Pose = 'stand' | 'walk' | 'sit' | 'sleep' | 'jump' | 'fall' | 'drag';
export type Mode = 'idle' | 'listening' | 'thinking' | 'speaking' | 'task';

export interface PetFrame {
  pose: Pose;
  mode: Mode;
  facing: 1 | -1;
  walkPhase: number;
  lookX: number;
  lookY: number;
  blink: number;
  mouth: number;
  t: number;
  excitement: number;
}

export const STATIC_FRAME: PetFrame = {
  pose: 'sit', mode: 'idle', facing: 1, walkPhase: 0, lookX: 0.2, lookY: 0, blink: 0, mouth: 0, t: 0, excitement: 0.3,
};

interface PetProps {
  animal: Animal;
  persona: Persona;
  frame: PetFrame;
  size: number;
  className?: string;
}

// --------------------------------------------------------------------------- //
// Pieces
// --------------------------------------------------------------------------- //
function Leg({ x, y, angle, len, color, paw }: { x: number; y: number; angle: number; len: number; color: string; paw: string }) {
  return (
    <g transform={`rotate(${angle} ${x} ${y})`}>
      <rect x={x - 6.5} y={y - 6} width={13} height={len + 6} rx={6.5} fill={color} />
      <ellipse cx={x + 2.5} cy={y + len} rx={9} ry={5.5} fill={paw} />
    </g>
  );
}

function Eye({ cx, cy, f, p, animal, persona, closed, wide }: {
  cx: number; cy: number; f: PetFrame; p: Palette; animal: Animal; persona: Persona; closed: boolean; wide: boolean;
}) {
  if (closed) {
    return <path d={`M${cx - 7} ${cy} Q${cx} ${cy + 6} ${cx + 7} ${cy}`} stroke={p.outline} strokeWidth={2.6} fill="none" strokeLinecap="round" />;
  }
  const lx = Math.max(-1, Math.min(1, f.lookX)) * 2.6;
  const ly = Math.max(-1, Math.min(1, f.lookY)) * 2.6;
  const ry = wide ? 10.5 : 9.5;
  return (
    <g>
      <ellipse cx={cx} cy={cy} rx={8} ry={ry} fill="#fff" stroke={p.outline} strokeWidth={1.2} />
      {animal === 'cat' ? (
        <>
          <ellipse cx={cx + lx} cy={cy + ly} rx={6} ry={7.5} fill={p.iris} />
          <ellipse cx={cx + lx} cy={cy + ly} rx={wide ? 3.4 : 2.1} ry={6.2} fill="#141414" />
        </>
      ) : (
        <ellipse cx={cx + lx} cy={cy + ly} rx={5.6} ry={6.8} fill={p.iris} />
      )}
      <circle cx={cx + lx + 2} cy={cy + ly - 2.6} r={1.9} fill="#fff" />
      {persona === 'eva' && (
        <path d={`M${cx + 4} ${cy - ry + 1.5} l4 -4 M${cx + 6.5} ${cy - ry + 4} l4.5 -2.5 M${cx + 1} ${cy - ry} l2 -4.5`}
          stroke={p.outline} strokeWidth={1.6} strokeLinecap="round" />
      )}
    </g>
  );
}

function Head({ animal, persona, p, f }: { animal: Animal; persona: Persona; p: Palette; f: PetFrame }) {
  const sleeping = f.pose === 'sleep';
  const listening = f.mode === 'listening';
  const closed = sleeping || f.blink > 0.5;
  const wide = f.pose === 'drag' || f.pose === 'fall' || listening;
  const mouthOpen = Math.max(f.mode === 'speaking' ? f.mouth : 0, f.pose === 'drag' ? 0.35 : 0);
  const earLift = listening ? 1 : f.mode === 'thinking' ? 0.3 : 0;
  const tilt = f.mode === 'thinking' ? -6 : listening ? 5 : 0;

  return (
    <g transform={`rotate(${tilt} 138 112)`}>
      {/* ears behind head (cat) */}
      {animal === 'cat' && (
        <g>
          <g transform={`rotate(${-earLift * 6} 124 62) scale(1) `}>
            <path d="M110 74 L116 38 L138 58 Z" fill={p.fur} stroke={p.outline} strokeWidth={1.4} strokeLinejoin="round" />
            <path d="M116 66 L119 46 L131 58 Z" fill={p.earInner} />
          </g>
          <g transform={`rotate(${earLift * 6} 156 58)`}>
            <path d="M140 56 L162 34 L168 70 Z" fill={p.fur} stroke={p.outline} strokeWidth={1.4} strokeLinejoin="round" />
            <path d="M146 56 L160 42 L163 64 Z" fill={p.earInner} />
          </g>
        </g>
      )}
      {/* head */}
      <circle cx={138} cy={86} r={33} fill={p.fur} stroke={p.outline} strokeWidth={1.5} />
      {animal === 'cat' && (
        <path d="M124 58 q4 8 0 14 M138 55 q3 8 0 15 M152 58 q-3 8 0 14" stroke={p.furDark} strokeWidth={3} fill="none" strokeLinecap="round" />
      )}
      {animal === 'dog' && persona === 'eva' && <ellipse cx={124} cy={78} rx={12} ry={10} fill={p.furDark} opacity={0.55} />}

      {/* eyes & brows */}
      <Eye cx={128} cy={82} f={f} p={p} animal={animal} persona={persona} closed={closed} wide={wide} />
      <Eye cx={151} cy={80} f={f} p={p} animal={animal} persona={persona} closed={closed} wide={wide} />
      {persona === 'adam' && !sleeping && (
        <g stroke={p.outline} strokeWidth={3} strokeLinecap="round">
          <path d={`M121 ${68 - earLift * 3} l12 ${-1 - earLift}`} />
          <path d={`M145 ${66 - earLift * 3} l12 ${1 - earLift}`} />
        </g>
      )}
      {persona === 'eva' && (
        <g fill={p.cheek} opacity={0.65}>
          <ellipse cx={120} cy={98} rx={6} ry={3.5} />
          <ellipse cx={166} cy={95} rx={6} ry={3.5} />
        </g>
      )}

      {/* muzzle, nose, mouth */}
      {animal === 'dog' ? (
        <g>
          <ellipse cx={152} cy={101} rx={20} ry={13.5} fill={p.belly} stroke={p.outline} strokeWidth={1.1} />
          <ellipse cx={160} cy={93} rx={7.5} ry={5.5} fill={p.nose} />
          <ellipse cx={158} cy={91.5} rx={2.4} ry={1.4} fill="#fff" opacity={0.7} />
          {mouthOpen > 0.06 ? (
            <g>
              <ellipse cx={159} cy={106 + mouthOpen * 2} rx={7.5} ry={2.5 + mouthOpen * 7} fill="#7A1F2B" />
              <ellipse cx={159} cy={109 + mouthOpen * 4.5} rx={5} ry={1.5 + mouthOpen * 3} fill="#F07A8A" />
            </g>
          ) : (
            <path d="M160 98 v4 M149 103 q5 6 11 1 q6 5 11 -1" stroke={p.outline} strokeWidth={2} fill="none" strokeLinecap="round" />
          )}
        </g>
      ) : (
        <g>
          <circle cx={153} cy={100} r={6.5} fill={p.belly} />
          <circle cx={165} cy={100} r={6.5} fill={p.belly} />
          <path d="M155 92 L164 92 L159.5 97.5 Z" fill={p.nose} />
          {mouthOpen > 0.06 ? (
            <ellipse cx={159.5} cy={104 + mouthOpen * 2} rx={5} ry={1.8 + mouthOpen * 6} fill="#7A1F2B" />
          ) : (
            <path d="M159.5 97.5 q-3.5 6 -7.5 3 M159.5 97.5 q3.5 6 7.5 3" stroke={p.outline} strokeWidth={1.8} fill="none" strokeLinecap="round" />
          )}
          <g stroke={p.outline} strokeWidth={1.1} opacity={0.7} strokeLinecap="round">
            <path d="M147 99 L124 94 M147 102 L124 104" />
            <path d="M171 99 L192 93 M171 102 L192 103" />
          </g>
        </g>
      )}

      {/* floppy dog ears in front */}
      {animal === 'dog' && (
        <g>
          <ellipse cx={112} cy={86} rx={11} ry={24} fill={p.ear} stroke={p.outline} strokeWidth={1.2}
            transform={`rotate(${18 - earLift * 48} 116 64)`} />
          <ellipse cx={166} cy={80} rx={10} ry={22} fill={p.ear} stroke={p.outline} strokeWidth={1.2}
            transform={`rotate(${-14 + earLift * 46} 160 60)`} />
        </g>
      )}

      {/* persona accessories on the head */}
      {persona === 'eva' && (
        <g transform={`translate(${animal === 'cat' ? 128 : 136} ${animal === 'cat' ? 58 : 54})`}>
          <path d="M0 0 L-11 -8 L-11 8 Z" fill={p.accent} stroke={p.outline} strokeWidth={0.8} />
          <path d="M0 0 L11 -8 L11 8 Z" fill={p.accent} stroke={p.outline} strokeWidth={0.8} />
          <circle r={3.6} fill={p.accent2} stroke={p.accent} strokeWidth={1.2} />
        </g>
      )}
    </g>
  );
}

function Tail({ animal, p, f, base }: { animal: Animal; p: Palette; f: PetFrame; base: 'stand' | 'sit' | 'sleep' }) {
  const wagSpeed = 6 + f.excitement * 12;
  const wag = f.pose === 'sleep' ? Math.sin(f.t * 1.2) * 3 : Math.sin(f.t * (animal === 'dog' ? wagSpeed : 2.2)) * (animal === 'dog' ? 18 : 9);
  if (base === 'sleep') {
    return <path d="M52 168 Q26 186 64 188 Q104 190 126 184" stroke={p.fur} strokeWidth={animal === 'dog' ? 9 : 7} fill="none" strokeLinecap="round" />;
  }
  if (base === 'sit') {
    return (
      <g transform={`rotate(${wag * 0.5} 66 172)`}>
        <path d={animal === 'dog' ? 'M66 172 Q44 182 34 166' : 'M66 174 Q36 184 30 160 Q26 142 40 134'}
          stroke={p.fur} strokeWidth={animal === 'dog' ? 9 : 7} fill="none" strokeLinecap="round" />
      </g>
    );
  }
  return (
    <g transform={`rotate(${wag} 54 124)`}>
      {animal === 'dog' ? (
        <path d="M56 124 Q36 110 42 88" stroke={p.fur} strokeWidth={9} fill="none" strokeLinecap="round" />
      ) : (
        <path d="M56 126 Q30 122 34 98 Q38 78 24 64" stroke={p.fur} strokeWidth={7} fill="none" strokeLinecap="round" />
      )}
    </g>
  );
}

function NeckAccessory({ animal, persona, p }: { animal: Animal; persona: Persona; p: Palette }) {
  if (persona === 'adam' && animal === 'dog') {
    // bandana
    return (
      <g>
        <path d="M112 106 Q134 122 160 110 L150 118 Q140 138 130 120 Z" fill={p.accent} stroke={p.outline} strokeWidth={1} />
        <circle cx={128} cy={116} r={1.6} fill="#fff" />
        <circle cx={140} cy={118} r={1.6} fill="#fff" />
        <circle cx={135} cy={125} r={1.4} fill="#fff" />
      </g>
    );
  }
  return (
    <g>
      <path d="M112 108 Q134 122 160 110" stroke={p.accent} strokeWidth={6} fill="none" strokeLinecap="round" />
      {animal === 'cat' ? (
        <g>
          <circle cx={136} cy={121} r={5.5} fill={persona === 'adam' ? p.accent2 : '#FFD54A'} stroke={p.outline} strokeWidth={1} />
          <path d="M132 122 h8" stroke={p.outline} strokeWidth={1} />
        </g>
      ) : (
        <path d="M136 117 l-4 6 h8 z" fill="#FFD54A" stroke={p.outline} strokeWidth={0.8} />
      )}
    </g>
  );
}

function Body({ animal, persona, p, f }: { animal: Animal; persona: Persona; p: Palette; f: PetFrame }) {
  const pose = f.pose;
  const phase = f.walkPhase;
  const swing = pose === 'walk' ? 26 : 0;
  const legAngle = (offset: number) => (pose === 'walk' ? Math.sin(phase + offset) * swing : 0);
  const air = pose === 'jump' || pose === 'fall';
  const dangling = pose === 'drag';
  const bob = pose === 'walk' ? Math.abs(Math.sin(phase)) * -2.5 : pose === 'stand' ? Math.sin(f.t * 2) * 0.6 : 0;

  const markings = (
    <>
      {animal === 'dog' && persona === 'eva' && (
        <g fill={p.furDark} opacity={0.6}>
          <ellipse cx={80} cy={120} rx={14} ry={9} />
          <ellipse cx={106} cy={124} rx={7} ry={5} />
        </g>
      )}
      {animal === 'cat' && (
        <path d="M74 108 q5 10 2 18 M90 105 q5 10 2 19 M106 106 q4 10 1 18" stroke={p.furDark} strokeWidth={3.2} fill="none" strokeLinecap="round" />
      )}
    </>
  );

  if (pose === 'sleep') {
    return (
      <g>
        <Tail animal={animal} p={p} f={f} base="sleep" />
        <ellipse cx={98} cy={162} rx={56} ry={24} fill={p.fur} stroke={p.outline} strokeWidth={1.5} />
        <ellipse cx={104} cy={172} rx={36} ry={10} fill={p.belly} />
        <g transform="translate(0 50)">{markings}</g>
        <ellipse cx={150} cy={182} rx={14} ry={6} fill={p.belly} stroke={p.outline} strokeWidth={1} />
        <ellipse cx={168} cy={184} rx={13} ry={5.5} fill={p.belly} stroke={p.outline} strokeWidth={1} />
        <g transform="translate(14 46) rotate(8 138 86)">
          <NeckAccessory animal={animal} persona={persona} p={p} />
          <Head animal={animal} persona={persona} p={p} f={f} />
        </g>
      </g>
    );
  }

  if (pose === 'sit') {
    return (
      <g>
        <Tail animal={animal} p={p} f={f} base="sit" />
        <Leg x={132} y={136} angle={0} len={46} color={p.furDark} paw={p.furDark} />
        <g transform="rotate(-30 100 158)">
          <ellipse cx={96} cy={140} rx={44} ry={27} fill={p.fur} stroke={p.outline} strokeWidth={1.5} />
          <ellipse cx={104} cy={150} rx={28} ry={12} fill={p.belly} />
          {markings}
        </g>
        <ellipse cx={80} cy={164} rx={22} ry={19} fill={p.fur} stroke={p.outline} strokeWidth={1.4} />
        <ellipse cx={94} cy={183} rx={12} ry={5.5} fill={p.belly} stroke={p.outline} strokeWidth={1} />
        <Leg x={120} y={136} angle={0} len={46} color={p.fur} paw={p.belly} />
        <g transform="translate(-4 -10)">
          <NeckAccessory animal={animal} persona={persona} p={p} />
          <Head animal={animal} persona={persona} p={p} f={f} />
        </g>
      </g>
    );
  }

  // stand / walk / jump / fall / drag
  const frontA = air ? -38 : dangling ? 8 : 0;
  const backA = air ? 38 : dangling ? -8 : 0;
  return (
    <g transform={`translate(0 ${bob}) ${dangling ? 'rotate(-6 100 120)' : ''}`}>
      <Tail animal={animal} p={p} f={f} base="stand" />
      {/* far legs */}
      <Leg x={84} y={142} angle={backA + legAngle(Math.PI)} len={40} color={p.furDark} paw={p.furDark} />
      <Leg x={128} y={142} angle={frontA + legAngle(0)} len={40} color={p.furDark} paw={p.furDark} />
      {/* body */}
      <ellipse cx={96} cy={130} rx={47} ry={28} fill={p.fur} stroke={p.outline} strokeWidth={1.5} />
      <ellipse cx={100} cy={142} rx={30} ry={12} fill={p.belly} />
      {markings}
      {/* near legs */}
      <Leg x={72} y={142} angle={backA + legAngle(0)} len={40} color={p.fur} paw={p.belly} />
      <Leg x={116} y={142} angle={frontA + legAngle(Math.PI)} len={40} color={p.fur} paw={p.belly} />
      <NeckAccessory animal={animal} persona={persona} p={p} />
      <Head animal={animal} persona={persona} p={p} f={f} />
    </g>
  );
}

// --------------------------------------------------------------------------- //
// State props (drawn un-mirrored)
// --------------------------------------------------------------------------- //
function StateProps({ f, p }: { f: PetFrame; p: Palette }): JSX.Element | null {
  const mx = (x: number) => (f.facing === 1 ? x : 200 - x);
  if (f.pose === 'sleep') {
    return (
      <g fontFamily="'Comic Sans MS', 'Chalkboard SE', 'Comic Neue', sans-serif" fontWeight={700} fill={p.accent}>
        {[0, 1, 2].map((i) => {
          const k = ((f.t * 0.45 + i / 3) % 1);
          return (
            <text key={i} x={mx(150 + k * 26)} y={128 - k * 70} fontSize={10 + k * 12} opacity={Math.sin(k * Math.PI)}>z</text>
          );
        })}
      </g>
    );
  }
  if (f.mode === 'thinking') {
    const dots = [0, 1, 2].map((i) => 0.3 + 0.7 * Math.max(0, Math.sin(f.t * 5 - i * 0.9)));
    return (
      <g>
        <circle cx={mx(160)} cy={52} r={3} fill="#fff" stroke={p.outline} strokeWidth={1} />
        <circle cx={mx(168)} cy={40} r={5} fill="#fff" stroke={p.outline} strokeWidth={1} />
        <ellipse cx={mx(182)} cy={20} rx={17} ry={12} fill="#fff" stroke={p.outline} strokeWidth={1.2} />
        {dots.map((o, i) => <circle key={i} cx={mx(174 + i * 8)} cy={20} r={2.4} fill={p.outline} opacity={o} />)}
      </g>
    );
  }
  if (f.mode === 'listening') {
    const pulse = 0.4 + 0.6 * Math.abs(Math.sin(f.t * 4));
    const s = f.facing;
    return (
      <g stroke={p.accent} strokeWidth={3} fill="none" strokeLinecap="round" opacity={pulse}>
        <path d={`M${mx(182)} 70 q${8 * s} 10 0 20`} />
        <path d={`M${mx(190)} 64 q${13 * s} 16 0 32`} />
      </g>
    );
  }
  if (f.mode === 'task') {
    const rot = (f.t * 140) % 360;
    const cx = mx(178);
    const cy = 30;
    return (
      <g transform={`rotate(${rot} ${cx} ${cy})`}>
        {Array.from({ length: 8 }, (_, i) => (
          <rect key={i} x={cx - 2.5} y={cy - 15} width={5} height={7} rx={1} fill={p.accent} transform={`rotate(${i * 45} ${cx} ${cy})`} />
        ))}
        <circle cx={cx} cy={cy} r={10} fill={p.accent} />
        <circle cx={cx} cy={cy} r={4} fill="#fff" />
      </g>
    );
  }
  return null;
}

// --------------------------------------------------------------------------- //
export function Pet({ animal, persona, frame, size, className }: PetProps) {
  const p = PALETTES[`${animal}-${persona}`];
  const airborne = frame.pose === 'jump' || frame.pose === 'fall' || frame.pose === 'drag';
  return (
    <svg viewBox="0 0 200 200" width={size} height={size} className={className} style={{ overflow: 'visible' }}
      role="img" aria-label={`${persona === 'adam' ? 'Adam' : 'Eva'} the ${animal}`}>
      {!airborne && <ellipse cx={100} cy={189} rx={frame.pose === 'sleep' ? 66 : 54} ry={7} fill="#000" opacity={0.16} />}
      <g transform={frame.facing === -1 ? 'translate(200 0) scale(-1 1)' : undefined}>
        <Body animal={animal} persona={persona} p={p} f={frame} />
      </g>
      <StateProps f={frame} p={p} />
    </svg>
  );
}

