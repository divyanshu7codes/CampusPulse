import { Compass } from 'lucide-react'
import { LinkButton } from '../components/ui/Button'
import { EmptyState } from '../components/ui/Feedback'

export default function NotFound() {
  return (
    <div className="container page page-narrow">
      <EmptyState icon={<Compass size={28} />} title="This page doesn’t exist" action={<><LinkButton to="/" variant="secondary">Go home</LinkButton><LinkButton to="/browse">Browse reports</LinkButton></>}>
        Check the address, or head back to the reports.
      </EmptyState>
    </div>
  )
}
