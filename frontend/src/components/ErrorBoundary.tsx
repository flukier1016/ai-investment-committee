import { Component, type ReactNode } from 'react'
import { tf } from '../prefs'

/** 单个页面渲染出错时只替换内容区：导航还在，换页即恢复（由 key 重置）。 */
export default class ErrorBoundary extends Component<{ children: ReactNode }, { message: string }> {
  state = { message: '' }

  static getDerivedStateFromError(error: unknown) {
    return { message: error instanceof Error ? error.message : String(error) }
  }

  render() {
    if (!this.state.message) return this.props.children
    return (
      <div className="error-block" role="alert">
        {tf('页面渲染出错：', 'This page failed to render: ')}{this.state.message}
      </div>
    )
  }
}
