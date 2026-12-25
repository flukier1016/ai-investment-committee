import type { ReactNode } from 'react'
import { saveConfig, savedConfig } from '../config'
import { tf } from '../prefs'

/** 加载失败：说明原因，并给出继续走下去的按钮。
 *  本页用到保存的配置时，问题可能就出在配置上，多给一个改用默认配置的出口。 */
export default function LoadError({ error, reload, usesSavedConfig = false, children }: {
  error: Error
  reload: () => void
  usesSavedConfig?: boolean
  /** 别的出路，如返回链接 */
  children?: ReactNode
}) {
  return (
    <div className="error-block" role="alert">
      <p>{tf('加载失败：', 'Failed to load: ')}{error.message}</p>
      <button className="pref-btn" type="button" onClick={reload}>{tf('重试', 'Try again')}</button>
      {usesSavedConfig && savedConfig() && (
        <button className="pref-btn" type="button" onClick={() => { saveConfig(null); reload() }}>
          {tf('改用默认配置', 'Use the default settings')}
        </button>
      )}
      {children}
    </div>
  )
}
