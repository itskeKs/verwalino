import subprocess

from pytest_bdd import then, when

# Wording decided by the owner on #625; deliberately not imported from the renderer.
OBJECTION_NOTICE = (
    'Hinweis: Einwendungen gegen diese Abrechnung sind dem Vermieter spätestens bis zum Ablauf des zwölften '
    'Monats nach Zugang dieser Abrechnung mitzuteilen. Nach Ablauf dieser Frist können Einwendungen nicht mehr '
    'geltend gemacht werden, es sei denn, die verspätete Geltendmachung ist nicht zu vertreten '
    '(§ 556 Abs. 3 Satz 5 und 6 BGB).')


@when('the manager finalizes the statements and downloads their PDFs')
def finalize_and_download_statements(world):
    pdfs = {'GEWERBE': [], 'WOHNUNG': []}
    for row in world.data['commercial']['rows']:
        url = f"/api/settlements/{row['run']['id']}"
        answer = world.act('POST', url + '/finalize', json={})
        assert answer.status_code == 200, world.describe_response()
        answer = world.act('GET', url + '/pdf')
        assert answer.status_code == 200, world.describe_response()
        content = subprocess.run(['pdftotext', '-', '-'], input=answer.content, capture_output=True, check=True).stdout.decode()
        pdfs[row['unit']['usage_type']].append(' '.join(content.split()))
    world.data['statement_pdfs'] = pdfs


@then("each flat's PDF states the objection period in its final wording")
def flat_pdfs_state_the_period(world):
    flats = world.data['statement_pdfs']['WOHNUNG']
    assert len(flats) == 2
    assert all(OBJECTION_NOTICE in content for content in flats)


@then('no PDF calls its wording preliminary')
def no_pdf_is_preliminary(world):
    for content in sum(world.data['statement_pdfs'].values(), []):
        for placeholder in ('vorläufig', 'vorlaeufig', 'fachlich abzustimmen', 'Hinweistext'):
            assert placeholder not in content


@then("the shop's PDF carries no notice on the objection period")
def shop_pdf_has_no_notice(world):
    shop, = world.data['statement_pdfs']['GEWERBE']
    for absent in ('Hinweis', 'Einwendungen', '§ 556'):
        assert absent not in shop
