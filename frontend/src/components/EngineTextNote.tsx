import { usePrefs } from '../prefs'

/** 英文界面里跟在引擎原文后面的一句说明：决策记录是中文写的，引用时不翻译。 */
export default function EngineTextNote() {
  const { lang } = usePrefs()
  if (lang !== 'en') return null
  return <p className="footnote">Text quoted from the decision record stays in Chinese, the language the engine writes in.</p>
}
