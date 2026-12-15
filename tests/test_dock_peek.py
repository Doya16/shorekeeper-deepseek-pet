"""The tucked pose has its own art (贴边探头), and a drag or hover that the mouse does not hold ends by itself."""
import pathlib,tempfile,time,unittest
from unittest.mock import patch
from PySide6.QtCore import QEvent,QPoint,QPointF,Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication
from shorekeeper_pet import pet as module
from shorekeeper_pet.bindings import GESTURE_SECONDS,BindingMap,PlaybackController
from shorekeeper_pet.config_io import save_atomic


class PeekBindingTests(unittest.TestCase):
    def setUp(self):
        self.map=BindingMap({'a':{'idle':'one','hover':'two','drag':'one'}},['one','two','three'],set())

    def test_peek_follows_the_hover_art_until_it_gets_its_own(self):
        self.assertIn('peek',self.map.states)
        self.assertEqual(self.map.resolve('a','peek')['asset'],'two')
        self.map.set('hover',asset='three');self.assertEqual(self.map.resolve('a','peek')['asset'],'three')
        self.assertFalse(self.map.resolve('a','peek')['custom'])
        self.map.set('peek',asset='one');self.map.set('hover',asset='two')
        self.assertEqual(self.map.resolve('a','peek')['asset'],'one');self.assertTrue(self.map.resolve('a','peek')['custom'])
        self.map.reset('peek');self.assertEqual(self.map.resolve('a','peek')['asset'],'two')

    def test_a_saved_peek_choice_survives_a_reload_and_a_missing_one_falls_back(self):
        self.map.set('peek',asset='three')
        restored=BindingMap(self.map.defaults,['one','two','three'],set(),self.map.to_dict())
        self.assertEqual(restored.resolve('a','peek')['asset'],'three')
        gone=BindingMap(self.map.defaults,['one','two'],set(),{'peek':{'asset':'three'}})
        self.assertEqual(gone.resolve('a','peek')['asset'],'two')

    def test_without_hover_there_is_no_peek(self):
        self.assertNotIn('peek',BindingMap({'a':{'idle':'one'}},['one'],set()).states)


class GestureTimingTests(unittest.TestCase):
    def setUp(self):
        self.map=BindingMap({'a':{s:'gif' for s in ('idle','thinking','working','pet','drag','hover','drop')}},['gif'],{'pet','drop'})
        self.p=PlaybackController(lambda state:self.map.resolve('a',state),lambda aid:(1000,1800))

    def test_a_held_drag_or_hover_lasts_until_the_mouse_ends_it(self):
        for state in ('drag','hover'):
            self.p.enter(state,0,'interaction',held=True);self.p.tick(9999);self.assertEqual(self.p.state,state)

    def test_a_loose_drag_or_hover_ends_by_itself(self):
        for owner in ('interaction','chain','live'):
            for state in ('drag','hover'):
                self.p.enter(state,0,owner);self.p.tick(GESTURE_SECONDS-.01);self.assertEqual(self.p.state,state,(owner,state))
                self.p.tick(GESTURE_SECONDS);self.assertEqual(self.p.state,'idle',(owner,state))

    def test_a_loose_gesture_ignores_hold_and_its_own_loop_time_still_counts(self):
        self.map.set('drag',next_state='hold');self.p.enter('drag',0);self.p.tick(GESTURE_SECONDS);self.assertEqual(self.p.state,'idle')
        self.map.set('hover',loop_seconds=9);self.p.enter('hover',0);self.p.tick(8.9);self.assertEqual(self.p.state,'hover')
        self.p.tick(9);self.assertEqual(self.p.state,'idle')

    def test_a_chained_hover_ends_and_the_task_comes_back(self):
        self.map.set('pet',next_state='hover');self.p.set_live('working','turn',0);self.p.enter('pet',1)
        self.p.tick(4);self.assertEqual((self.p.state,self.p.owner),('hover','chain'))
        self.p.tick(4+GESTURE_SECONDS);self.assertEqual(self.p.state,'idle')

    def test_a_new_live_state_interrupts_a_loose_gesture_but_not_a_held_one(self):
        self.p.enter('drag',0,'interaction',held=True);self.p.set_live('working','one',1);self.assertEqual(self.p.state,'drag')
        self.p.enter('drag',2,'live');self.p.set_live('thinking','two',3);self.assertEqual(self.p.state,'thinking')

    def test_a_settings_preview_of_a_gesture_is_left_to_the_studio(self):
        self.p.enter('drag',0,'preview');self.p.tick(9999);self.assertEqual(self.p.state,'drag')


class PetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([]);cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=pathlib.Path(self.temp.name)/'settings.json'
        save_atomic(self.path,dict(appearance=dict(audio_muted=True)))
        self.patch=patch.object(module,'SETTINGS',self.path);self.patch.start()
        self.pet=module.Pet(offline=True);self.pet.timer.stop();self.pet.slow_timer.stop();self.pet.hover_timer.stop()
        self.pet.show();self.pet.update_layout()
        self.now=[100.];d=self.pet.edge_dock;d.clock=lambda:self.now[0];d.idle=lambda:0.

    def tearDown(self):
        for w in (self.pet.cost_float,self.pet.confetti):w.hide()
        self.pet.cost_float.animation.stop();self.pet.confetti.timer.stop();self.pet.edge_dock.animation.stop()
        self.pet.voice.stop();self.pet.hide();self.patch.stop();self.temp.cleanup()

    def long_ago(self):self.pet.controller.started=time.monotonic()-600

    def tuck_right(self):
        p=self.pet;area=p.screen_area();p.drag_offset=QPoint(10,10);p.drag_origin=QPoint(0,0);p.dragged=True
        p.move(area.right()-p.width()//2,300);local=QPointF(10,10)
        p.mouseReleaseEvent(QMouseEvent(QEvent.Type.MouseButtonRelease,local,local+QPointF(p.pos()),Qt.MouseButton.LeftButton,Qt.MouseButton.NoButton,Qt.KeyboardModifier.NoModifier))
        d=p.edge_dock
        for _ in range(int(p.options['dock_tuck_seconds'])+2):
            self.now[0]+=1;d.update();d.animation.stop()
            if d.docked:p.move(d.target(d.tucked))
        p.controller.enter('idle',time.monotonic(),'live');p.tick();self.assertTrue(d.tucked)

    def other_asset(self,*avoid):
        return next(a for a in module.ASSETS if a not in avoid)

    def test_tucked_she_shows_the_peek_art_which_can_differ_from_hover(self):
        p=self.pet;self.tuck_right();hover=p.binding('hover')['asset']
        self.assertEqual(p.animation_id,hover)
        mine=self.other_asset(hover,p.binding('idle')['asset']);self.assertTrue(p.set_binding('peek',asset=mine))
        self.assertEqual(p.animation_id,mine);self.assertEqual(p.binding('hover')['asset'],hover)
        self.assertEqual(module.load_settings()['bindings']['peek'],dict(asset=mine))
        p.reset_binding('peek');self.assertEqual(p.animation_id,hover)

    def test_dragging_with_the_mouse_is_held_until_release(self):
        p=self.pet;local=QPointF(p.pet_rect.center()*p.scale_factor)
        p.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress,local,local+QPointF(p.pos()),Qt.MouseButton.LeftButton,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier))
        moved=local+QPointF(40,0)
        p.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove,moved,moved+QPointF(p.pos()),Qt.MouseButton.NoButton,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier))
        self.assertEqual(p.state,'drag');self.assertTrue(p.controller.held)
        self.long_ago();p.tick();self.assertEqual(p.state,'drag')

    def test_a_drag_or_hover_started_without_the_mouse_does_not_get_stuck(self):
        p=self.pet
        for state in ('drag','hover'):
            p.react(state);self.assertEqual(p.state,state);self.assertFalse(p.controller.held)
            self.long_ago();p.tick();self.assertEqual(p.state,'idle',state)

    def test_a_live_drag_row_gives_way_to_the_next_task_state(self):
        p=self.pet;base=dict(message='',title='t',thread_id='a',stale=False,active=True,started=time.time(),events=[])
        p.on_status(dict(base,state='drag',turn_id='voice'));self.assertEqual(p.state,'drag')
        p.on_status(dict(base,state='thinking',turn_id='1'));self.assertEqual(p.state,'thinking')

    def test_the_peek_pose_takes_the_hover_voice_until_it_has_its_own(self):
        p=self.pet;hover=p.binding('hover');peek=p.binding('peek')
        self.assertEqual(peek['audio_clips'],hover['audio_clips']);self.assertEqual(peek['audio_policy'],hover['audio_policy'])
        self.assertFalse(peek['custom'])
        mine=[dict(file='audio/mine.ogg',subtitle='我在这儿哦',title='',enabled=True)]
        p.set_binding('peek',audio_clips=mine,audio_policy='occasional')
        peek=p.binding('peek');self.assertEqual([c['file'] for c in peek['audio_clips']],['audio/mine.ogg'])
        self.assertEqual(peek['audio_policy'],'occasional');self.assertEqual(p.binding('hover')['audio_clips'],hover['audio_clips'])
        p.reset_binding('peek');self.assertEqual(p.binding('peek')['audio_clips'],hover['audio_clips'])

    def test_tucking_says_the_peek_line_and_that_line_does_not_bring_her_out(self):
        p=self.pet;calls=[]
        p.voice.trigger=lambda state,binding,options,**kw:calls.append(state) or True
        self.tuck_right();self.assertIn('peek',calls)
        d=p.edge_dock;p.voice.busy=True;p.voice.selected_state='peek'
        try:
            self.assertFalse(d.busy());self.now[0]+=1;d.update();self.assertTrue(d.tucked)
            p.voice.selected_state='done';self.assertTrue(d.busy())
        finally:p.voice.busy=False;p.voice.selected_state=None

    def test_tucking_says_the_line_and_shows_the_bubble_each_as_chosen(self):
        p=self.pet;calls=[];p.voice.trigger=lambda state,binding,options,**kw:calls.append(state) or True
        clip=dict(file='a.wav',bubble_text='藏好啦',enabled=True)
        p.set_binding('peek',audio_clips=[clip],audio_enabled=False,bubble_mode='audio')
        self.tuck_right();self.assertNotIn('peek',calls);self.assertEqual(p.said_text,'藏好啦')  # no sound, only the bubble
        self.assertTrue(p.edge_dock.tucked)  # the bubble does not bring her out
        p.said_text='';p.peek_caption_at=-1e12;calls.clear();p.set_binding('peek',bubble_mode='off');p.on_tucked()
        self.assertEqual((calls,p.said_text),([],''))  # neither
        p.set_binding('peek',audio_enabled=True);p.on_tucked();self.assertEqual(calls,['peek']);self.assertEqual(p.said_text,'')

    def test_previewing_the_peek_voice_from_the_studio_works(self):
        p=self.pet;p.preview_binding('peek');self.assertEqual(p.state,'peek');p.bubble_text()


class PeakDefaultsTests(unittest.TestCase):
    def test_by_default_a_switch_in_the_balance_box_and_old_defaults_move_once(self):
        from importlib import import_module
        appearance=import_module(module.__package__+'.appearance').appearance
        fresh=appearance({})
        self.assertEqual((fresh['peak_badge_place'],fresh['peak_badge_size'],fresh['peak_countdown_size']),('quota',15,15))
        old=appearance(dict(appearance=dict(peak_badge_place='pet',peak_badge_size=12,peak_countdown_size=11,peak_badge_x=16)))
        self.assertEqual((old['peak_badge_place'],old['peak_badge_size'],old['peak_countdown_size'],old['peak_badge_x']),('quota',15,15,24))
        chosen=appearance(dict(appearance=dict(peak_badge_place='pet',peak_badge_size=12,peak_sizes_rev=2)))
        self.assertEqual((chosen['peak_badge_place'],chosen['peak_badge_size']),('pet',12))  # a later choice stays


class PeakBadgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([]);cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=pathlib.Path(self.temp.name)/'settings.json'
        # Most cases here are about the mark beside the pet, which is no longer the default place.
        save_atomic(self.path,dict(appearance=dict(audio_muted=True,peak_badge_place='pet',peak_sizes_rev=2)))
        self.patch=patch.object(module,'SETTINGS',self.path);self.patch.start()
        self.pet=module.Pet(offline=True);self.pet.timer.stop();self.pet.slow_timer.stop();self.pet.hover_timer.stop()
        self.pet.show();self.pet.update_layout()

    def tearDown(self):
        self.pet.voice.stop();self.pet.hide();self.patch.stop();self.temp.cleanup()

    def test_shown_in_the_lower_left_of_the_pet_when_placed_there(self):
        p=self.pet;b=p.peak_badge;self.assertTrue(b.isVisible())
        r=p.pet_rect;s=p.scale_factor;c=b.geometry().center()
        self.assertLess(c.x(),(r.left()+r.width()*.3)*s);self.assertGreater(c.x(),r.left()*s+2)
        self.assertGreater(c.y(),(r.top()+r.height()*.7)*s)
        self.assertTrue(b.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))

    def test_menu_switches_it_off_and_on(self):
        p=self.pet;menu=p.context_menu()
        action=next(a for a in menu.actions() if a.text()=='点击关闭峰谷时刻');action.trigger()
        self.assertFalse(p.options['peak_badge']);self.assertFalse(p.peak_badge.isVisible())
        self.assertFalse(module.load_settings()['appearance']['peak_badge'])
        menu.deleteLater();menu=p.context_menu()
        action=next(a for a in menu.actions() if a.text()=='点击显示峰谷时刻');action.trigger()
        self.assertTrue(p.peak_badge.isVisible());menu.deleteLater()

    def test_style_colour_size_and_position_follow_the_settings(self):
        p=self.pet;b=p.peak_badge
        small=b.width();p.set_option('peak_badge_size',30);self.assertGreater(b.width(),small)
        p.set_option('peak_badge_x',90);p.set_option('peak_badge_y',10)
        r=p.pet_rect;s=p.scale_factor;c=b.geometry().center()
        self.assertGreater(c.x(),(r.left()+r.width()*.6)*s);self.assertLess(c.y(),(r.top()+r.height()*.4)*s)
        p.set_option('peak_badge_style','text');p.set_option('peak_badge_valley_color','#123456');p.set_option('peak_badge_peak_color','#abcdef')
        b.info=dict(b.info,peak=False);self.assertEqual(b.colour().name(),'#123456')
        b.preview_other(5);self.assertEqual(b.colour().name(),'#abcdef');self.assertTrue(b.peak())
        image=b.grab().toImage();self.assertFalse(image.isNull())
        p.set_option('peak_badge_peak_color','red');self.assertEqual(p.options['peak_badge_peak_color'],'#ff3b30')

    def test_the_countdown_sits_under_the_mark_and_can_move_on_its_own(self):
        p=self.pet;b=p.peak_badge;c=b.countdown
        self.assertTrue(c.isVisible());self.assertAlmostEqual(c.geometry().center().x(),b.geometry().center().x(),delta=2)
        self.assertGreaterEqual(c.geometry().top(),b.geometry().center().y())
        p.set_option('peak_badge_x',60);self.assertAlmostEqual(c.geometry().center().x(),b.geometry().center().x(),delta=2)  # bound: moves along
        p.set_option('peak_countdown_bound',False);p.set_option('peak_countdown_x',90);p.set_option('peak_countdown_y',10)
        r=p.pet_rect;s=p.scale_factor
        self.assertGreater(c.geometry().center().x(),(r.left()+r.width()*.7)*s);self.assertLess(c.geometry().center().y(),(r.top()+r.height()*.3)*s)
        p.set_option('peak_countdown',False);self.assertFalse(c.isVisible())

    def test_the_countdown_colour_follows_the_mark_unless_chosen(self):
        p=self.pet;b=p.peak_badge;b.info=dict(b.info,peak=True)
        self.assertEqual(b.countdown_colour().name(),p.options['peak_badge_peak_color'])
        p.set_option('peak_countdown_follow',False);p.set_option('peak_countdown_color','#123456')
        self.assertEqual(b.countdown_colour().name(),'#123456')
        self.assertFalse(b.countdown.grab().toImage().isNull())

    def test_the_tooltip_says_what_it_is_and_counts_down(self):
        from shorekeeper_pet.peak_badge import tooltip_html,countdown_text
        self.assertEqual(countdown_text(2*3600+13*60+5),'02h13m05s');self.assertEqual(countdown_text(63*3600),'63h00m00s')
        self.assertEqual(countdown_text(None),'--h--m--s')
        self.assertEqual(tooltip_html(True,65),'<b>DeepSeek 高峰时段</b><br>现在调用 DSH 将按谷时的两倍计费。<br>距离谷时还有：00h01m05s<br>右键桌宠可以关闭这个提示点')
        self.assertEqual(tooltip_html(False,65),'<b>DeepSeek 谷值时段</b><br>现在调用 DSH 收费只有峰时的一半。<br>距离峰时还有：00h01m05s<br>右键桌宠可以关闭这个提示点')
        p=self.pet;b=p.peak_badge;centre=QPointF(b.geometry().center())
        self.assertTrue(b.hit(centre));self.assertTrue(b.hit(QPointF(b.countdown.geometry().center())))
        self.assertFalse(b.hit(QPointF(p.pet_rect.center()*p.scale_factor)))
        from PySide6.QtGui import QHelpEvent
        event=QHelpEvent(QEvent.Type.ToolTip,centre.toPoint(),p.mapToGlobal(centre.toPoint()))
        self.assertTrue(p.event(event));self.assertTrue(b.tip_shown)

    def test_locked_the_mark_and_countdown_fade_with_her(self):
        p=self.pet;b=p.peak_badge;c=b.countdown;self.assertTrue(b.isVisible() and c.isVisible());b.seconds=lambda:3600  # a still countdown
        alpha=lambda w:sum(w.grab().toImage().pixelColor(x,y).alpha() for y in range(w.height()) for x in range(w.width()))
        solid=(alpha(b),alpha(c))
        p.set_option('interaction_locked',True)
        with patch('shorekeeper_pet.pointer_mode.QCursor.pos',return_value=p.mapToGlobal(b.geometry().center())):p.pointer_mode.refresh()
        self.assertAlmostEqual(p.pointer_mode.avatar_opacity,1-p.options['locked_hover_transparency']/100)  # over the mark counts as over her
        self.assertLess(alpha(b),solid[0]*.8);self.assertLess(alpha(c),solid[1]*.8)
        with patch('shorekeeper_pet.pointer_mode.QCursor.pos',return_value=p.mapToGlobal(QPoint(-50,-50))):p.pointer_mode.refresh()
        self.assertEqual(p.pointer_mode.avatar_opacity,1.0);self.assertEqual((alpha(b),alpha(c)),solid)
        p.set_option('interaction_locked',False)

    def test_locked_the_switch_takes_no_clicks(self):
        p=self.pet;p.set_option('peak_badge_place','quota');mark=p.peak_switch_rect().center()
        self.assertTrue(p.peak_quota_hit(mark))
        p.set_option('interaction_locked',True);self.assertFalse(p.peak_quota_hit(mark));self.assertFalse(p.peak_badge.hit(mark))
        for kind,buttons in ((QEvent.Type.MouseButtonPress,Qt.MouseButton.LeftButton),(QEvent.Type.MouseButtonRelease,Qt.MouseButton.NoButton)):
            e=QMouseEvent(kind,mark,mark+QPointF(p.pos()),Qt.MouseButton.LeftButton,buttons,Qt.KeyboardModifier.NoModifier)
            (p.mousePressEvent if kind==QEvent.Type.MouseButtonPress else p.mouseReleaseEvent)(e)
        self.assertEqual(p.options['peak_badge_quota_view'],'balance')
        p.update_quota_cursor(mark.toPoint());self.assertNotEqual(p.cursor().shape(),Qt.CursorShape.PointingHandCursor)
        p.set_option('interaction_locked',False)

    def test_the_settings_preview_places_the_mark_and_an_unbound_countdown_by_dragging(self):
        from importlib import import_module
        view=import_module(module.__package__+'.previews').CardPreview(self.pet,'peak');p=self.pet
        def drag(start,end):
            for kind,at,buttons in ((QEvent.Type.MouseButtonPress,start,Qt.MouseButton.LeftButton),(QEvent.Type.MouseMove,end,Qt.MouseButton.LeftButton),(QEvent.Type.MouseButtonRelease,end,Qt.MouseButton.NoButton)):
                e=QMouseEvent(kind,at,at,Qt.MouseButton.LeftButton if kind!=QEvent.Type.MouseMove else Qt.MouseButton.NoButton,buttons,Qt.KeyboardModifier.NoModifier)
                {QEvent.Type.MouseButtonPress:view.mousePressEvent,QEvent.Type.MouseMove:view.mouseMoveEvent,QEvent.Type.MouseButtonRelease:view.mouseReleaseEvent}[kind](e)
        box,centre,*_=view.peak_spots();target=QPointF(box.left()+box.width()*.7,box.top()+box.height()*.3)
        drag(centre,target);self.assertEqual((p.options['peak_badge_x'],p.options['peak_badge_y']),(70,30))
        p.set_option('peak_countdown_bound',False);spot=view.peak_spots()[3];end=QPointF(box.left()+box.width()*.5,box.bottom())
        drag(spot.center(),end);self.assertEqual((p.options['peak_countdown_x'],p.options['peak_countdown_y']),(50,100))
        p.set_option('peak_badge_place','quota');x=p.options['peak_badge_x'];drag(centre,target);self.assertEqual(p.options['peak_badge_x'],x)  # nothing to drag there

    def test_in_the_balance_box_a_click_on_the_mark_switches_the_view(self):
        p=self.pet;b=p.peak_badge;p.set_option('peak_badge_place','quota')
        self.assertFalse(b.isVisible());self.assertFalse(b.countdown.isVisible())
        balance=p.quota_display_label();hit=p.quota_hit_rect()
        mark=p.peak_switch_rect().center();rest=QPointF(hit.left()+hit.width()*.6,hit.center().y())
        self.assertLess(p.peak_switch_rect().right(),hit.left())  # the switch sits outside the box, at its left
        box=p.quota_rect.size();p.set_option('peak_badge',False);self.assertEqual(p.quota_rect.size(),box)  # the box is unchanged
        p.set_option('peak_badge',True);hit=p.quota_hit_rect();mark=p.peak_switch_rect().center();rest=QPointF(hit.left()+hit.width()*.6,hit.center().y())
        self.assertTrue(b.hit(mark));self.assertFalse(b.hit(rest))
        def click(at):
            for kind,buttons in ((QEvent.Type.MouseButtonPress,Qt.MouseButton.LeftButton),(QEvent.Type.MouseButtonRelease,Qt.MouseButton.NoButton)):
                e=QMouseEvent(kind,at,at+QPointF(p.pos()),Qt.MouseButton.LeftButton,buttons,Qt.KeyboardModifier.NoModifier)
                (p.mousePressEvent if kind==QEvent.Type.MouseButtonPress else p.mouseReleaseEvent)(e)
        refreshed=[];p.refresh_quota=lambda:refreshed.append(1)
        click(mark);self.assertEqual(p.options['peak_badge_quota_view'],'peak')
        self.assertRegex(p.quota_display_label(),r'^(峰|谷) · \d{2,}h\d{2}m\d{2}s$')
        click(mark);self.assertEqual(p.quota_display_label(),balance)
        click(rest);self.assertEqual(refreshed,[1])  # the rest of the box still refreshes the balance
        self.assertFalse(p.grab().toImage().isNull())


if __name__=='__main__':unittest.main()
