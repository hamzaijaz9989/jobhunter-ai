"""E-mail sorting accuracy, from real-world patterns (bodies invented)."""
import pytest

from app.services.inbox import classify
from app.services.sources.alerts import MARKETPLACES

S = sorted({d for m in MARKETPLACES.values() for d in m.senders} | {"wellfound.com"})
UNSUB = "\n\nYou are receiving this e-mail because you subscribed. Unsubscribe | Manage notifications"


@pytest.mark.parametrize("subject,body,sender,expected", [
    # newsletters / social / marketing are not recruiter mail
    ("Is It Time To License Healthcare AI Agents Like a Doctor?", "AI agents applications in hospitals..." + UNSUB,
     "newsletters-noreply@linkedin.com", "other"),
    ("Who Owns the Digital Employee? Governing AI Agents After Go-Live", "the job of an AI agent..." + UNSUB,
     "newsletters-noreply@linkedin.com", "other"),
    ("Responsible AI Governance: The Next Enterprise Operating Advantage", "application of AI, hiring trends" + UNSUB,
     "newsletters-noreply@linkedin.com", "other"),
    ("You can get INSTANT CREDIT CARD Approval without any paperwork", "Submit your application today! Approval in minutes." + UNSUB,
     "info@examplebank.test", "other"),
    ("New on JobPortalX: the official partner of a job board", "Hiring made easy for employers. Post a job." + UNSUB,
     "no-reply@jobportalx.test", "other"),
    ("Alex just messaged you", "Hi, are you open to a call about an interview?", "messages-noreply@linkedin.com", "other"),
    ("See Sam's and other people's connections", "", "notifications-noreply@linkedin.com", "other"),
    # job alerts, even when an advert in the digest mentions an interview
    ("New jobs: Remote Sales Partner (Commission-Based) at Acme Remote", "Our interview process is quick. Unfortunately..." + UNSUB,
     "team@hi.wellfound.com", "job_alert"),
    ("Sales Development Representative @ Contoso", "Apply now. Interview within 48 hours." + UNSUB,
     "donotreply@match.indeed.com", "job_alert"),
    ("Fabrikam is hiring for a SaaS role", "See the job" + UNSUB, "jobs-noreply@linkedin.com", "job_alert"),
    # confirmations
    ("Robin, your application was sent to Northwind IT", "Your application was sent to Northwind IT." + UNSUB,
     "jobs-noreply@linkedin.com", "acknowledgement"),
    ("Thanks for applying to Brightline", "Hi Robin, thanks for applying for the BDR position." + UNSUB,
     "noreply@candidates.workablemail.com", "acknowledgement"),
    # real recruiter mail is still recognised
    ("Interview invitation - Backend Developer", "We would like to invite you to an interview on Tuesday.",
     "sara@suedwind.example", "interview"),
    ("Your application at Suedwind", "Unfortunately we have decided to move forward with other candidates.",
     "hr@suedwind.example", "rejection"),
    ("Interview invitation via Indeed", "The employer invites you to an interview.", "noreply@indeedemail.com", "interview"),
    ("Business Development role at CloudNova", "Hi Robin, I came across your profile and think you would be a great fit.",
     "ayesha@cloudnova.example", "recruiter"),
    ("Next steps", "Hi, we reviewed your CV and would like to schedule a call this week. Unsubscribe from our talent pool",
     "talent@acme.example", "interview"),
])
def test_classify(subject, body, sender, expected):
    assert classify(subject, body, sender, S) == expected


def test_stored_mail_is_resorted_once_without_touching_linked_mail(client):
    from app.db import session_scope, utcnow
    from app.models import Application, EmailMessage, Job, Setting
    from app.services.inbox import resort_stored
    from tests.test_applications import _job
    jid = _job()
    with session_scope() as s:
        s.query(Setting).filter_by(key="inbox_rules_version").delete()
        j = s.get(Job, jid)
        a = Application(job_id=j.id, status="submitted", method="email")
        s.add(a); s.flush()
        s.add_all([
            EmailMessage(gmail_id="rs-1", direction="in", from_addr="newsletters-noreply@linkedin.com", sent_at=utcnow(),
                         subject="Responsible AI Governance", body_text="application" + UNSUB, classification="recruiter"),
            EmailMessage(gmail_id="rs-2", direction="in", from_addr="newsletters-noreply@linkedin.com", sent_at=utcnow(),
                         subject="Responsible AI Governance", body_text="application" + UNSUB, classification="interview",
                         application_id=a.id)])
    with session_scope() as s:
        assert resort_stored(s) >= 1
        assert resort_stored(s) == 0  # once
    with session_scope() as s:
        assert s.query(EmailMessage).filter_by(gmail_id="rs-1").one().classification == "other"
        assert s.query(EmailMessage).filter_by(gmail_id="rs-2").one().classification == "interview"  # linked: untouched
