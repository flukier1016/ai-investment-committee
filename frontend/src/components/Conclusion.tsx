import type { CSSProperties } from 'react'
import { t, usePrefs } from '../prefs'

const NEUTRAL = '战术观点接近中性，目标权重贴近 Risk Parity 战略底仓'

/** 引擎的结论句式是固定的（pipeline.py 的 _conclusion），逐段换成英文；有一段认不出就返回 null。 */
function inEnglish(text: string): string | null {
  const parts = text.replace(/。$/, '').split('；').map((part) => {
    const regime = part.match(/^宏观象限判定为(.+)$/)
    if (regime) return `macro regime: ${t(regime[1])}`
    const cash = part.match(/^现金保留 (\S+) 作为流动性缓冲$/)
    if (cash) return `${cash[1]} held in cash as a liquidity buffer`
    if (part === NEUTRAL) return 'tactical views are close to neutral, so the target stays near the Risk Parity base'
    const stances = part.split('、').map((item) => item.match(/^(显著超配|超配|显著低配|低配)(.+)（([+-])(\S+)%）$/))
    if (!stances.every((stance) => stance !== null)) return null
    return stances.map(([, tier, bucket, sign, size]) =>
      `${t(tier).toLowerCase()} ${t(bucket)} (${sign === '-' ? '−' : '+'}${size}pp)`).join(', ')
  })
  if (parts.includes(null)) return null
  const sentence = parts.join('; ')
  return `${sentence[0].toUpperCase()}${sentence.slice(1)}.`
}

/** 最终结论。英文界面写成英文；旧记录里认不出的句子照原文显示。 */
export default function Conclusion({ text, style }: { text: string; style?: CSSProperties }) {
  const { lang } = usePrefs()
  const english = lang === 'en' ? inEnglish(text) : null
  return english ? <p style={style}>{english}</p> : <p style={style} lang="zh-CN">{text}</p>
}
