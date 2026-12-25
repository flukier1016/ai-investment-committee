import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { tf } from '../prefs'

/** 决策编号的链接：引擎生成的编号都能按编号重放（末段 12 位是默认配置，18 位是自定义配置）；
 *  别的写法（旧记录、测试编号）只显示文字。 */
export default function DecisionLink({ id, children }: { id?: string | null; children?: ReactNode }) {
  const content = children ?? id
  if (!id || !/_[0-9a-f]{12}([0-9a-f]{6})?$/.test(id)) return <>{content}</>
  return (
    <Link className="decision-link" to={`/trace?decision=${id}`} title={tf(`打开 ${id} 的溯源`, `Open the trace of ${id}`)}>
      {content}
    </Link>
  )
}
