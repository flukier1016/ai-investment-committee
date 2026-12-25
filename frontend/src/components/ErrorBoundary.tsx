import { Component, type ReactNode } from 'react'
import { tf } from '../prefs'

/** 按需下载的页面没有下到。 */
export class PageNotDownloaded extends Error {}

/** 单个页面出错时只替换内容区，导航照常可用；没下到的页面只有重新加载才会再下一次。 */
export default class ErrorBoundary extends Component<{ children: ReactNode }, { error: unknown }> {
  state = { error: null as unknown }

  static getDerivedStateFromError(error: unknown) {
    return { error }
  }

  render() {
    const { error } = this.state
    if (error === null) return this.props.children
    return (
      <div className="error-block" role="alert">
        <p>
          {error instanceof PageNotDownloaded
            ? tf('这一页没有下载下来：可能断网了，也可能网站刚更新过。', 'This page did not download. You may be offline, or the site may have just been updated.')
            : <>{tf('页面渲染出错：', 'This page failed to render: ')}{error instanceof Error ? error.message : String(error)}</>}
        </p>
        <button className="pref-btn" type="button" onClick={() => window.location.reload()}>{tf('重新加载', 'Reload')}</button>
      </div>
    )
  }
}
