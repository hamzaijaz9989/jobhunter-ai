"""A made-up LinkedIn-style feed screenshot (three columns, several posts) for capture tests.
All names, companies and numbers are fictional."""
from PIL import Image, ImageDraw, ImageFont

BG, CARD, TEXT = (244, 242, 238), (255, 255, 255), (30, 30, 30)
MAIN_POST = [
    "We're Hiring – Business Development Specialist", "Company: Lumina Retail Pvt. Ltd.", "Location: Gulberg, Lahore",
    "Job Type: Full-Time (On-site)", "Timing: 11:00 AM – 7:00 PM", "Job Responsibilities:",
    "Identify and pursue new business opportunities.", "Arrange and conduct meetings with prospective investors.",
    "Requirements:", "Bachelor's degree preferred.", "1–3 years of relevant experience.",
    "Salary: Market Competitive + Attractive Commission", "Apply Now: 03001234567", "Send your CV to our HR Department.",
]


def feed(dark: bool = False, main: list[str] | None = None) -> Image.Image:
    bg, card, text = ((0, 0, 0), (27, 31, 35), (230, 230, 230)) if dark else (BG, CARD, TEXT)
    img = Image.new("RGB", (1900, 1150), bg)
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 17)
    b = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 19)
    # top navigation bar (white, full width)
    d.rectangle((0, 0, 1900, 62), fill=card)
    for i, w in enumerate(["Home", "My Network", "Jobs", "Messaging", "Notifications"]):
        d.text((680 + i * 100, 36), w, fill=text, font=f)
    # left: your profile and counters
    d.rounded_rectangle((235, 95, 505, 400), 8, fill=card)
    for i, s in enumerate(["Sample User", "Account Manager at Demo Traders", "Lahore, Punjab", "Profile viewers 145",
                           "Post impressions 103"]):
        d.text((255, 230 + i * 30), s, fill=text, font=f)
    # right: an ad that itself talks about hiring
    d.rounded_rectangle((1262, 95, 1637, 410), 8, fill=card)
    for i, s in enumerate(["See who's hiring", "on LinkedIn", "Try Premium for free"]):
        d.text((1285, 140 + i * 40), s, fill=text, font=b)
    # centre: end of the previous post
    d.rounded_rectangle((537, 70, 1223, 140), 8, fill=card)
    d.text((551, 92), "Congratulations to our team on the quarterly award!", fill=text, font=f)
    # centre: the post in the middle of the screen
    d.rounded_rectangle((537, 155, 1223, 1000), 8, fill=card)
    d.text((551, 170), "Example Colleague likes this", fill=text, font=f)
    d.line((551, 200, 1208, 200), fill=(225, 225, 225) if not dark else (60, 60, 60))
    d.ellipse((551, 215, 611, 275), fill=(120, 140, 180))
    d.text((621, 215), "Fatima Example • 3rd+", fill=text, font=b)
    d.text((621, 241), "Human Resources Executive @ Lumina Retail", fill=text, font=f)
    d.text((1133, 220), "+ Follow", fill=(10, 102, 194), font=b)
    for i, s in enumerate(main or MAIN_POST):
        d.text((551, 300 + i * 25), s, fill=text, font=f)
    d.text((570, 960), "9", fill=text, font=f)
    # centre: the next post (an ad)
    d.rounded_rectangle((537, 1015, 1223, 1150), 8, fill=card)
    d.text((621, 1030), "Contoso Bank", fill=text, font=b)
    d.text((621, 1056), "Promoted", fill=text, font=f)
    d.text((551, 1100), "We're hiring brilliant minds – explore careers at Contoso Bank", fill=text, font=f)
    return img
